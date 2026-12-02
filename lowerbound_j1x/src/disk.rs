//! External sort and merge-difference BFS; the in-memory loops stay untouched.
use super::*;
use std::cmp::Reverse;
use std::collections::{BinaryHeap, HashSet, VecDeque};
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufReader, BufWriter, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering::Relaxed};
use std::sync::Arc;
use std::time::{Duration, Instant};
mod sample;
pub(super) use sample::sample;

const MAGIC: &[u8; 8] = b"CLBRUN01";
const ZIP_MAGIC: &[u8; 8] = b"CLBZIP01";
const HEADER: u64 = 32;
const ZIP_BLOCK: u64 = 65_536;
const FINISH_RANGES: u64 = 64;
const MAX_BYTES: usize = 80;
const FAN_IN: usize = 32;
const IO_BUFFER: usize = 64 * 1024;
const HASH_INIT: u64 = 0xcbf29ce484222325;
fn invalid(message: impl Into<String>) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message.into())
}
fn hash_bytes(hash: &mut u64, bytes: &[u8]) {
    for &b in bytes {
        *hash = (*hash ^ b as u64).wrapping_mul(0x100000001b3);
    }
}
trait Key: Copy + Ord + Send + Sync {
    const BYTES: usize;
    // Arrays compare their first word first. u128 already encodes least significant byte first.
    const WORDS_MSW_FIRST: bool;
    fn pack(s: &State, n: usize) -> Self;
    fn unpack(&self, n: usize) -> State;
    fn encode(&self, bytes: &mut [u8]);
    fn decode(bytes: &[u8]) -> Self;
}
impl Key for u128 {
    const BYTES: usize = 16;
    const WORDS_MSW_FIRST: bool = false;
    fn pack(s: &State, n: usize) -> Self {
        pack(s, n)
    }
    fn unpack(&self, n: usize) -> State {
        unpack(*self, n)
    }
    fn encode(&self, bytes: &mut [u8]) {
        bytes.copy_from_slice(&self.to_le_bytes());
    }
    fn decode(bytes: &[u8]) -> Self {
        u128::from_le_bytes(bytes.try_into().unwrap())
    }
}
impl<const W: usize> Key for [u64; W] {
    const BYTES: usize = 8 * W;
    const WORDS_MSW_FIRST: bool = true;
    fn pack(s: &State, n: usize) -> Self {
        pack_w::<W>(s, n)
    }
    fn unpack(&self, n: usize) -> State {
        unpack_w(self, n)
    }
    fn encode(&self, bytes: &mut [u8]) {
        for (x, b) in self.iter().zip(bytes.chunks_exact_mut(8)) {
            b.copy_from_slice(&x.to_le_bytes());
        }
    }
    fn decode(bytes: &[u8]) -> Self {
        let mut key = [0; W];
        for (x, b) in key.iter_mut().zip(bytes.chunks_exact(8)) {
            *x = u64::from_le_bytes(b.try_into().unwrap());
        }
        key
    }
}
// In compact mode the most significant *used* words sort first. This keeps
// common high lane codes together when the differences are encoded.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
struct Compact<const W: usize>([u64; W]);
impl<const W: usize> Key for Compact<W> {
    const BYTES: usize = 8 * W;
    const WORDS_MSW_FIRST: bool = true;
    fn pack(s: &State, n: usize) -> Self {
        let mut words = pack_w::<W>(s, n);
        words.reverse();
        Self(words)
    }
    fn unpack(&self, n: usize) -> State {
        let mut words = self.0;
        words.reverse();
        unpack_w(&words, n)
    }
    fn encode(&self, bytes: &mut [u8]) {
        self.0.encode(bytes)
    }
    fn decode(bytes: &[u8]) -> Self {
        Self(<[u64; W]>::decode(bytes))
    }
}

#[derive(Clone, Copy, Default)]
struct Options {
    prej: bool,
    compact: bool,
    zip: bool,
    save: Option<Duration>,
}
fn compact_env() -> io::Result<Option<bool>> {
    match std::env::var("COLORLB_DISK_KEY").as_deref() {
        Ok("compact") => Ok(Some(true)),
        Ok("v1") => Ok(Some(false)),
        Err(std::env::VarError::NotPresent) => Ok(None),
        _ => Err(invalid("COLORLB_DISK_KEY expects compact or v1")),
    }
}

impl Options {
    fn read() -> io::Result<Self> {
        let enabled = |name| match std::env::var(name).as_deref() {
            Ok("1") => Ok(true),
            Ok("0") | Err(std::env::VarError::NotPresent) => Ok(false),
            _ => Err(invalid(format!("{name} expects 0 or 1"))),
        };
        let compact = compact_env()?.unwrap_or(false);
        let save = match std::env::var("COLORLB_DISK_SAVE_SECS") {
            Ok(v) => Some(Duration::from_secs(v.parse().map_err(|_| {
                invalid("COLORLB_DISK_SAVE_SECS expects nonnegative whole seconds")
            })?)),
            Err(std::env::VarError::NotPresent) => None,
            Err(e) => return Err(invalid(e.to_string())),
        };
        Ok(Self {
            prej: enabled("COLORLB_DISK_PREJ")?,
            compact,
            zip: enabled("COLORLB_DISK_ZIP")?,
            save,
        })
    }
}

#[derive(Clone, Debug)]
struct Run {
    name: String,
    count: u64,
    hash: u64,
    bytes: u64,
}

// Reorder whole LE words to get an LE integer whose order agrees with K::cmp.
// The transformation is its own inverse. The checksum input and raw anchors always
// use the original encode() bytes.
fn reverse_words<K: Key>(bytes: &mut [u8]) {
    if K::WORDS_MSW_FIRST {
        for i in 0..bytes.len() / 16 {
            let j = bytes.len() - 8 * (i + 1);
            let (prefix, tail) = bytes.split_at_mut(j);
            prefix[i * 8..i * 8 + 8].swap_with_slice(&mut tail[..8]);
        }
    }
}
fn write_delta(out: &mut impl Write, prev: &[u8], next: &[u8]) -> io::Result<u64> {
    let mut diff = [0u8; MAX_BYTES];
    let mut borrow = false;
    for i in 0..next.len() {
        let (a, b) = next[i].overflowing_sub(prev[i]);
        let (value, c) = a.overflowing_sub(borrow as u8);
        diff[i] = value;
        borrow = b || c;
    }
    debug_assert!(!borrow);
    let used = diff[..next.len()]
        .iter()
        .rposition(|&v| v != 0)
        .expect("positive sorted delta")
        + 1;
    let mut encoded = [0u8; (MAX_BYTES * 8).div_ceil(7)];
    let mut acc = 0u16;
    let mut bits = 0;
    let mut len = 0;
    for &byte in &diff[..used] {
        acc |= (byte as u16) << bits;
        bits += 8;
        while bits >= 7 {
            encoded[len] = acc as u8 | 0x80;
            len += 1;
            acc >>= 7;
            bits -= 7;
        }
    }
    if acc != 0 {
        encoded[len] = acc as u8;
        len += 1;
    } else if encoded[len - 1] & 0x7f == 0 {
        // Seven significant bytes, for example, need only seven groups
        // when their highest byte is 1.
        len -= 1;
    }
    encoded[len - 1] &= 0x7f;
    out.write_all(&encoded[..len])?;
    Ok(len as u64)
}
fn read_delta(input: &mut impl Read, value: &mut [u8]) -> io::Result<u64> {
    let mut delta = [0u8; MAX_BYTES];
    let mut byte = [0u8];
    let bits = value.len() * 8;
    for shift in (0..bits).step_by(7) {
        input.read_exact(&mut byte)?;
        let group = byte[0] & 0x7f;
        if shift + 7 > bits && (group as u16) >> (bits - shift) != 0 {
            return Err(invalid("delta overflow"));
        }
        let i = shift / 8;
        let v = (group as u16) << (shift % 8);
        delta[i] |= v as u8;
        if i + 1 < value.len() {
            delta[i + 1] |= (v >> 8) as u8;
        }
        if byte[0] < 128 {
            if group == 0 {
                return Err(invalid("zero or overlong delta"));
            }
            let mut carry = false;
            for (a, d) in value.iter_mut().zip(delta) {
                let (b, c) = a.overflowing_add(d);
                let (sum, e) = b.overflowing_add(carry as u8);
                *a = sum;
                carry = c || e;
            }
            if carry {
                return Err(invalid("key overflow"));
            }
            return Ok((shift / 7 + 1) as u64);
        }
    }
    Err(invalid("unterminated delta"))
}

struct Zip {
    offsets: Vec<u64>,
    previous: [u8; MAX_BYTES],
    pos: u64,
}
impl Zip {
    fn new(offsets: Vec<u64>) -> Self {
        Self {
            offsets,
            previous: [0; MAX_BYTES],
            pos: HEADER,
        }
    }
}

struct RunWriter<K: Key> {
    out: BufWriter<File>,
    path: PathBuf,
    name: String,
    count: u64,
    hash: u64,
    last: Option<K>,
    zip: Option<Zip>,
}
impl<K: Key> RunWriter<K> {
    fn create(dir: &Path, name: String, zip: bool) -> io::Result<Self> {
        let path = dir.join(format!("{name}.tmp"));
        let mut out = BufWriter::with_capacity(IO_BUFFER, File::create(&path)?);
        out.write_all(&[0; HEADER as usize])?;
        Ok(Self {
            out,
            path,
            name,
            count: 0,
            hash: HASH_INIT,
            last: None,
            zip: zip.then(|| Zip::new(Vec::new())),
        })
    }
    fn push(&mut self, key: K) -> io::Result<()> {
        if self.last.is_some_and(|last| last >= key) {
            return Err(invalid("run must be strictly sorted"));
        }
        let mut storage = [0u8; MAX_BYTES];
        let bytes = &mut storage[..K::BYTES];
        key.encode(bytes);
        hash_bytes(&mut self.hash, bytes);
        if let Some(zip) = &mut self.zip {
            let anchor = self.count % ZIP_BLOCK == 0;
            if anchor {
                zip.offsets.push(zip.pos);
                self.out.write_all(bytes)?;
                zip.pos += K::BYTES as u64;
            }
            reverse_words::<K>(bytes);
            if !anchor {
                zip.pos += write_delta(&mut self.out, &zip.previous[..K::BYTES], bytes)?;
            }
            zip.previous[..K::BYTES].copy_from_slice(bytes);
        } else {
            self.out.write_all(bytes)?;
        }
        self.count += 1;
        self.last = Some(key);
        Ok(())
    }
    fn finish(mut self) -> io::Result<Run> {
        let (magic, bytes) = if let Some(zip) = self.zip {
            for offset in &zip.offsets {
                self.out.write_all(&offset.to_le_bytes())?;
            }
            (ZIP_MAGIC, zip.pos + zip.offsets.len() as u64 * 8)
        } else {
            (MAGIC, HEADER + self.count * K::BYTES as u64)
        };
        self.out.seek(SeekFrom::Start(0))?;
        self.out.write_all(magic)?;
        self.out.write_all(&(K::BYTES as u64).to_le_bytes())?;
        self.out.write_all(&self.count.to_le_bytes())?;
        self.out.write_all(&self.hash.to_le_bytes())?;
        self.out.flush()?;
        self.out.get_ref().sync_all()?;
        fs::rename(&self.path, self.path.with_file_name(&self.name))?;
        Ok(Run {
            name: self.name,
            count: self.count,
            hash: self.hash,
            bytes,
        })
    }
}

struct RunHeader {
    zip: bool,
    width: u64,
    count: u64,
    hash: u64,
}
impl RunHeader {
    fn read(input: &mut impl Read) -> io::Result<Self> {
        let mut h = [0; HEADER as usize];
        input.read_exact(&mut h)?;
        let zip = match &h[..8] {
            magic if magic == MAGIC => false,
            magic if magic == ZIP_MAGIC => true,
            _ => return Err(invalid("unrecognized run header")),
        };
        Ok(Self {
            zip,
            width: u64::from_le_bytes(h[8..16].try_into().unwrap()),
            count: u64::from_le_bytes(h[16..24].try_into().unwrap()),
            hash: u64::from_le_bytes(h[24..32].try_into().unwrap()),
        })
    }
}

struct RunReader<K: Key> {
    input: BufReader<File>,
    count: u64,
    remaining: u64,
    expected_hash: u64,
    hash: u64,
    last: Option<K>,
    zip: Option<Zip>,
    data_end: u64,
    check_hash: bool,
}
impl<K: Key> RunReader<K> {
    fn open(dir: &Path, run: &Run, compressed: bool) -> io::Result<Self> {
        let file = File::open(dir.join(&run.name))?;
        let mut input = BufReader::with_capacity(IO_BUFFER, file);
        let h = RunHeader::read(&mut input)?;
        if h.zip != compressed || h.count != run.count || h.hash != run.hash {
            return Err(invalid(format!("{}: wrong run header", run.name)));
        }
        Self::from_header(input, h)
    }

    fn from_header(mut input: BufReader<File>, h: RunHeader) -> io::Result<Self> {
        if h.width != K::BYTES as u64 {
            return Err(invalid("wrong run key width"));
        }
        let size = input.get_ref().metadata()?.len();
        let (zip, data_end) = if h.zip {
            let blocks = h.count.div_ceil(ZIP_BLOCK);
            let index = size
                .checked_sub(blocks * 8)
                .filter(|&p| p >= HEADER && p - HEADER >= h.count)
                .ok_or_else(|| invalid("invalid zip length"))?;
            input.seek(SeekFrom::Start(index))?;
            let mut offsets = Vec::new();
            for i in 0..blocks {
                let mut bytes = [0u8; 8];
                input.read_exact(&mut bytes)?;
                let offset = u64::from_le_bytes(bytes);
                if (i == 0 && offset != HEADER)
                    || offset >= index
                    || offsets.last().is_some_and(|&x| x >= offset)
                {
                    return Err(invalid("invalid zip block index"));
                }
                offsets.push(offset);
            }
            input.seek(SeekFrom::Start(HEADER))?;
            (Some(Zip::new(offsets)), index)
        } else {
            if h.count
                .checked_mul(K::BYTES as u64)
                .and_then(|s| s.checked_add(HEADER))
                != Some(size)
            {
                return Err(invalid("wrong run file length"));
            }
            (None, size)
        };
        Ok(Self {
            input,
            count: h.count,
            remaining: h.count,
            expected_hash: h.hash,
            hash: HASH_INIT,
            last: None,
            zip,
            data_end,
            check_hash: true,
        })
    }
    fn next(&mut self) -> io::Result<Option<K>> {
        if self.remaining == 0 {
            if self.zip.as_ref().is_some_and(|z| z.pos != self.data_end)
                || (self.check_hash && self.hash != self.expected_hash)
            {
                return Err(invalid("run length or checksum mismatch"));
            }
            return Ok(None);
        }
        let mut storage = [0u8; MAX_BYTES];
        let bytes = &mut storage[..K::BYTES];
        if let Some(zip) = &mut self.zip {
            let index = self.count - self.remaining;
            if index % ZIP_BLOCK == 0 {
                if zip.pos != zip.offsets[(index / ZIP_BLOCK) as usize] {
                    return Err(invalid("zip block offset mismatch"));
                }
                self.input.read_exact(bytes)?;
                zip.pos += K::BYTES as u64;
                zip.previous[..K::BYTES].copy_from_slice(bytes);
                reverse_words::<K>(&mut zip.previous[..K::BYTES]);
            } else {
                zip.pos += read_delta(&mut self.input, &mut zip.previous[..K::BYTES])?;
                bytes.copy_from_slice(&zip.previous[..K::BYTES]);
                reverse_words::<K>(bytes);
            }
            if zip.pos > self.data_end {
                return Err(invalid("zip payload extends into index"));
            }
        } else {
            self.input.read_exact(bytes)?;
        }
        hash_bytes(&mut self.hash, bytes);
        let key = K::decode(bytes);
        if self.last.is_some_and(|last| last >= key) {
            return Err(invalid("run is not strictly sorted"));
        }
        self.last = Some(key);
        self.remaining -= 1;
        Ok(Some(key))
    }

    // Only after full validation on recovery. A partial read cannot recheck a
    // whole-file FNV; resume checks all referenced files before seeking.
    fn seek_verified(&mut self, index: u64) -> io::Result<()> {
        self.last = None;
        self.hash = HASH_INIT;
        self.check_hash = index == 0;
        if index == self.count {
            self.remaining = 0;
            if let Some(z) = &mut self.zip {
                z.pos = self.data_end;
            }
            return Ok(());
        }
        let mut start = index;
        let pos = if let Some(zip) = &mut self.zip {
            start = index / ZIP_BLOCK * ZIP_BLOCK;
            zip.pos = zip.offsets[(index / ZIP_BLOCK) as usize];
            zip.pos
        } else {
            HEADER + index * K::BYTES as u64
        };
        self.input.seek(SeekFrom::Start(pos))?;
        self.remaining = self.count - start;
        for _ in start..index {
            self.next()?;
        }
        Ok(())
    }
    fn first_after(&mut self, verified_bound: Option<K>) -> io::Result<Option<K>> {
        let Some(bound) = verified_bound else {
            return self.next();
        };
        let step = if self.zip.is_some() { ZIP_BLOCK } else { 1 };
        let (mut lo, mut hi) = (0, self.count.div_ceil(step));
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            let pos = self.zip.as_ref().map_or_else(
                || HEADER + mid * K::BYTES as u64,
                |z| z.offsets[mid as usize],
            );
            self.input.seek(SeekFrom::Start(pos))?;
            let mut bytes = [0; MAX_BYTES];
            self.input.read_exact(&mut bytes[..K::BYTES])?;
            if K::decode(&bytes[..K::BYTES]) <= bound {
                lo = mid + 1;
            } else {
                hi = mid;
            }
        }
        let index = if self.zip.is_some() {
            lo.saturating_sub(1) * step
        } else {
            lo
        };
        self.seek_verified(index)?;
        loop {
            let key = self.next()?;
            if key.is_none_or(|k| k > bound) {
                return Ok(key);
            }
        }
    }
}
struct Merge<K: Key> {
    readers: Vec<RunReader<K>>,
    heap: BinaryHeap<Reverse<(K, usize)>>,
    last: Option<K>,
}
impl<K: Key> Merge<K> {
    fn open(dir: &Path, runs: &[Run], zip: bool, after: Option<K>) -> io::Result<Self> {
        let mut readers = Vec::new();
        let mut heap = BinaryHeap::new();
        for (i, run) in runs.iter().enumerate() {
            let mut reader = RunReader::open(dir, run, zip)?;
            if let Some(key) = reader.first_after(after)? {
                heap.push(Reverse((key, i)));
            }
            readers.push(reader);
        }
        Ok(Self {
            readers,
            heap,
            last: None,
        })
    }
    fn next(&mut self) -> io::Result<Option<K>> {
        while let Some(Reverse((key, i))) = self.heap.pop() {
            if let Some(next) = self.readers[i].next()? {
                self.heap.push(Reverse((next, i)));
            }
            if self.last != Some(key) {
                self.last = Some(key);
                return Ok(Some(key));
            }
        }
        Ok(None)
    }
}
#[derive(Debug)]
struct Checkpoint {
    g: u32,
    total: u64,
    elapsed: f64,
    status: String,
    prev: Vec<Run>,
    layer: Vec<Run>,
}
fn count(runs: &[Run]) -> u64 {
    runs.iter().map(|r| r.count).sum()
}
fn signature(n: usize, b: u32, bytes: usize, opt: Options) -> String {
    let mut sig = format!("colorlb-disk-v1 n={n} b={b} bytes={bytes} dp={} late={} joint={} approx={} ref={} exact={} order={} quick={} sym={} dom={} hdyn={} shared={} j1={}",
        use_dprime(), late_dprime(), use_joint(), use_japprox(), use_jref(), std::env::var("COLORLB_JEXACT").is_ok(),
        use_order(), use_quick(), use_sym(), use_dom(), use_hdyn(), use_shared(), use_j1());
    // Absence denotes the v1 default, including for pre-existing checkpoints.
    if opt.prej {
        sig.push_str(" prej=1");
    }
    if opt.compact {
        sig.push_str(" key=compact");
    }
    if opt.zip {
        sig.push_str(" zip=1");
    }
    if opt.save.is_some() {
        sig.push_str(" parts=1");
    }
    if use_j1() && (opt.prej || opt.compact || opt.zip || opt.save.is_some()) {
        // Preserve the v1 signature byte-for-byte in legacy mode. New modes
        // can also bind the range and budget that determine J1's pruning.
        for (name, default) in [("J1MIN", 0), ("J1MAX", usize::MAX), ("J1NODES", 0)] {
            let v = std::env::var(format!("COLORLB_{name}"))
                .ok()
                .and_then(|v| v.parse().ok())
                .unwrap_or(default);
            if v != default {
                sig.push_str(&format!(" {name}={v}"));
            }
        }
    }
    if use_j1() && use_joint() && j1max::enabled() {
        sig.push_str(&format!(" j1max_k={} j1max_nodes={} j1nodes={} depth_min={} depth_max={}",
            j1max::kmax(), j1max::node_limit(), j1_cap(),
            std::env::var("COLORLB_J1MIN").ok().and_then(|s| s.parse::<usize>().ok()).unwrap_or(0),
            j1_depth_max()));
        if j1max::depth_enabled() {
            sig.push_str(" j1x_depth=1");
        }
        if j1max::stay_enabled() {
            sig.push_str(" j1x_stay=1");
        }
        let global = j1max::global_mode();
        if global.g2 {
            sig.push_str(" j1x_g2=1");
        }
        if global.dig {
            sig.push_str(" j1x_dig=1");
        }
        if global.g3 {
            sig.push_str(" j1x_g3=1");
        }
        if global.order >= j1max::OrderRules::Ord {
            sig.push_str(" j1x_ord=1");
        }
        if global.order >= j1max::OrderRules::R2 {
            sig.push_str(" j1x_r2=1");
        }
        if global.order == j1max::OrderRules::R4 {
            sig.push_str(" j1x_r4=1");
        }
        if let Some(delta) = j1max::delta() {
            sig.push_str(&format!(" j1x_delta={delta}"));
        }
        if j1max::node_limit() != 0 && j1max::memo_exhausted() {
            sig.push_str(" j1x_memo_exhausted=1");
        }
    }
    sig
}
fn sync_dir(dir: &Path) -> io::Result<()> {
    File::open(dir)?.sync_all()
}
fn publish(dir: &Path, name: &str, bytes: &[u8]) -> io::Result<()> {
    let tmp = dir.join(format!("{name}.tmp"));
    let mut file = File::create(&tmp)?;
    file.write_all(bytes)?;
    file.sync_all()?;
    // Persist every referenced run rename before the manifest that needs it.
    sync_dir(dir)?;
    fs::rename(tmp, dir.join(name))?;
    sync_dir(dir)
}
fn record(r: &Run) -> String {
    format!("{} {} {}", r.name, r.count, r.hash)
}
fn parse_num<T: std::str::FromStr>(s: &str) -> io::Result<T> {
    s.parse().map_err(|_| invalid("invalid manifest number"))
}
fn parse_record(dir: &Path, fields: &[&str]) -> io::Result<Run> {
    if fields.len() != 3
        || !fields[0].ends_with(".bin")
        || !fields[0]
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'.')
    {
        return Err(invalid("bad manifest run name"));
    }
    Ok(Run {
        name: fields[0].to_string(),
        count: parse_num(fields[1])?,
        hash: parse_num(fields[2])?,
        bytes: fs::metadata(dir.join(fields[0]))?.len(),
    })
}
fn layer_name(g: u32, part: Option<usize>) -> String {
    match part {
        Some(k) => format!("layer-{g}.part-{k}.bin"),
        None => format!("layer-{g}.bin"),
    }
}
fn save_checkpoint(dir: &Path, sig: &str, cp: &Checkpoint) -> io::Result<u64> {
    let mut text = format!(
        "{sig}\n{} {} {:.9} {}\n",
        cp.g, cp.total, cp.elapsed, cp.status
    );
    for runs in [&cp.prev, &cp.layer] {
        if runs.is_empty() {
            text.push('-');
        }
        for (k, r) in runs.iter().enumerate() {
            if k != 0 {
                text.push(' ');
            }
            text.push_str(&record(r));
        }
        text.push('\n');
    }
    publish(dir, "checkpoint", text.as_bytes())?;
    Ok(text.len() as u64)
}

// A layer is an ordered sequence of disjoint runs. Open just one at a time.
struct Sequence<'a, K: Key> {
    runs: std::slice::Iter<'a, Run>,
    reader: Option<RunReader<K>>,
    dir: &'a Path,
    zip: bool,
    prior_end: Option<K>,
    after: Option<K>,
}
impl<'a, K: Key> Sequence<'a, K> {
    fn open(dir: &'a Path, runs: &'a [Run], zip: bool, mut offset: u64) -> io::Result<Self> {
        let mut runs = runs.iter();
        let mut reader = None;
        while let Some(run) = runs.as_slice().first() {
            if offset == 0 {
                break;
            }
            runs.next();
            if offset < run.count {
                let mut r = RunReader::open(dir, run, zip)?;
                r.seek_verified(offset)?;
                reader = Some(r);
                offset = 0;
                break;
            }
            offset -= run.count;
        }
        if offset != 0 {
            return Err(invalid("source offset past layer"));
        }
        Ok(Self {
            dir,
            runs,
            reader,
            zip,
            prior_end: None,
            after: None,
        })
    }
    fn next(&mut self) -> io::Result<Option<K>> {
        loop {
            if let Some(r) = &mut self.reader {
                if let Some(key) = r.next()? {
                    return Ok(Some(key));
                }
                if r.last.is_some() {
                    self.prior_end = r.last;
                }
            }
            let Some(run) = self.runs.next() else {
                return Ok(None);
            };
            let mut r = RunReader::open(self.dir, run, self.zip)?;
            let first = r.first_after(self.after)?;
            if first.is_some() {
                self.after = None;
            }
            if let (Some(last), Some(key)) = (self.prior_end, first) {
                if last >= key {
                    return Err(invalid("layer parts overlap or are out of order"));
                }
            }
            self.reader = Some(r);
            if first.is_some() {
                return Ok(first);
            }
        }
    }
}
fn load_checkpoint<K: Key>(
    dir: &Path,
    sig: &str,
    b: u32,
    n: usize,
    opt: Options,
) -> io::Result<Checkpoint> {
    let contents = fs::read_to_string(dir.join("checkpoint"))?;
    let mut lines = contents.lines();
    if lines.next() != Some(sig) {
        return Err(invalid("checkpoint settings/version mismatch"));
    }
    let f: Vec<_> = lines.next().unwrap_or("").split_whitespace().collect();
    if f.len() != 4 {
        return Err(invalid("bad checkpoint fields"));
    }
    let (g, total, elapsed, status): (u32, u64, f64, &str) =
        (parse_num(f[0])?, parse_num(f[1])?, parse_num(f[2])?, f[3]);
    if g >= b
        || !elapsed.is_finite()
        || elapsed < 0.0
        || !["running", "exhausted", "goal"].contains(&status)
    {
        return Err(invalid("bad checkpoint state"));
    }
    let mut read_layer = |depth: Option<u32>| -> io::Result<Vec<Run>> {
        let line = lines
            .next()
            .ok_or_else(|| invalid("missing checkpoint layer"))?;
        let Some(depth) = depth else {
            return if line == "-" {
                Ok(Vec::new())
            } else {
                Err(invalid("unexpected previous layer"))
            };
        };
        let fields: Vec<_> = line.split_whitespace().collect();
        let split = opt.save.is_some();
        if fields.is_empty()
            || fields.len() % 3 != 0
            || fields.len() > (if split { FINISH_RANGES as usize } else { 1 }) * 3
        {
            return Err(invalid("bad checkpoint layer list"));
        }
        fields
            .chunks(3)
            .enumerate()
            .map(|(k, f)| {
                if f[0] != layer_name(depth, split.then_some(k)) {
                    return Err(invalid("bad checkpoint layer name"));
                }
                parse_record(dir, f)
            })
            .collect()
    };
    let prev = read_layer(g.checked_sub(1))?;
    let layer = read_layer(Some(g))?;
    let size = count(&layer);
    if lines.next().is_some()
        || (status != "goal" && total < size)
        || (status == "running" && (size == 0 || g >= b - 1))
        || (status == "exhausted" && size != 0 && g != b - 1)
    {
        return Err(invalid("inconsistent checkpoint"));
    }
    for (runs, check_goal) in [(&prev, false), (&layer, status == "goal")] {
        let mut reader = Sequence::<K>::open(dir, runs, opt.zip, 0)?;
        let mut goal = false;
        while let Some(key) = reader.next()? {
            goal |= check_goal && is_goal(&key.unpack(n), n);
        }
        if check_goal && !goal {
            return Err(invalid("goal checkpoint has no goal"));
        }
    }
    Ok(Checkpoint {
        g,
        total,
        elapsed,
        status: status.into(),
        prev,
        layer,
    })
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Phase {
    Expand,
    Compact,
    Finish,
}
impl Phase {
    fn name(self) -> &'static str {
        match self {
            Self::Expand => "expand",
            Self::Compact => "compact",
            Self::Finish => "finish",
        }
    }
}
struct Progress<K> {
    phase: Phase,
    offset: u64,   // Number of fully expanded source keys.
    serial: usize, // First unused work filename.
    pending: VecDeque<Run>,
    merged: Vec<Run>,   // Outputs of the current merge pass.
    parts: Vec<Run>,    // Completed ranges of the new layer.
    through: Option<K>, // Inclusive upper bound, including rejected candidates.
    goal: bool,
    elapsed: f64, // Total proof time at the saved boundary, excluding downtime.
}
impl<K> Default for Progress<K> {
    fn default() -> Self {
        Self {
            phase: Phase::Expand,
            offset: 0,
            serial: 0,
            pending: VecDeque::new(),
            merged: Vec::new(),
            parts: Vec::new(),
            through: None,
            goal: false,
            elapsed: 0.,
        }
    }
}
impl<K> Progress<K> {
    fn work(&self) -> impl Iterator<Item = &Run> {
        self.pending.iter().chain(&self.merged)
    }
}

#[derive(Default)]
struct Usage {
    base: u64,     // Previous checkpoint, source and preceding layer.
    manifest: u64, // Currently published progress.
    work: u64,     // Includes inputs still protected by the last progress.
    output: u64,
    peak: u64,
    work_peak: u64,
    written_keys: u64,
    part_bytes: u64,
}
impl Usage {
    fn observe(&mut self, tmp: u64) {
        self.peak = self
            .peak
            .max(self.base + self.manifest + self.work + self.output + tmp);
        self.work_peak = self.work_peak.max(self.work);
    }
    fn add_work(&mut self, r: &Run, part: bool) {
        self.work += r.bytes;
        if part {
            self.part_bytes += r.bytes;
            self.written_keys += r.count;
        }
        self.observe(0);
    }
}
fn cleanup<K>(dir: &Path, cp: &Checkpoint, progress: Option<&Progress<K>>) -> io::Result<()> {
    let mut keep: HashSet<&str> = cp
        .prev
        .iter()
        .chain(&cp.layer)
        .map(|r| r.name.as_str())
        .collect();
    if let Some(p) = progress {
        keep.insert("progress");
        keep.extend(p.work().chain(&p.parts).map(|r| r.name.as_str()));
    }
    for entry in fs::read_dir(dir)? {
        let entry = entry?;
        let name = entry.file_name();
        let name = name.to_string_lossy();
        if !keep.contains(&*name)
            && (name.starts_with("work-")
                || name.starts_with("layer-")
                || name == "checkpoint.tmp"
                || name == "progress"
                || name == "progress.tmp")
        {
            fs::remove_file(entry.path())?;
        }
    }
    Ok(())
}

fn key_text<K: Key>(key: K) -> String {
    use std::fmt::Write;
    let mut bytes = [0; MAX_BYTES];
    key.encode(&mut bytes[..K::BYTES]);
    let mut text = String::with_capacity(2 * K::BYTES);
    for b in &bytes[..K::BYTES] {
        write!(text, "{b:02x}").unwrap();
    }
    text
}
struct Journal<'a> {
    dir: &'a Path,
    sig: &'a str,
    g: u32,
    interval: Option<Duration>,
    start: Instant,
    prior_elapsed: f64,
    last: Instant,
    protected: HashSet<String>,
    retired: Vec<Run>,
}
impl Journal<'_> {
    fn save<K: Key>(&mut self, p: &Progress<K>, u: &mut Usage) -> io::Result<()> {
        if !self
            .interval
            .is_some_and(|interval| self.last.elapsed() >= interval)
        {
            return Ok(());
        }
        let mut body = format!(
            "colorlb-progress-v1 {}\n{}\n{} {} {} {} {} {:.9}\n{} {} ",
            self.g,
            self.sig,
            p.phase.name(),
            p.offset,
            p.serial,
            p.goal,
            p.through.map(key_text).unwrap_or("-".into()),
            self.prior_elapsed + self.start.elapsed().as_secs_f64(),
            u.written_keys,
            u.part_bytes,
        );
        let peak_offset = body.len();
        body.push_str(&format!("{:020} {:020}\n", u.peak, u.work_peak));
        for (kind, r) in p
            .pending
            .iter()
            .map(|r| ("input", r))
            .chain(p.merged.iter().map(|r| ("merged", r)))
            .chain(p.parts.iter().map(|r| ("part", r)))
        {
            body.push_str(&format!("{kind} {}\n", record(r)));
        }
        // Fixed-width peak field and checksum trailer keep the manifest length stable.
        u.observe((body.len() + "fnv 0000000000000000\n".len()) as u64);
        body.replace_range(peak_offset..peak_offset + 20, &format!("{:020}", u.peak));
        let mut hash = HASH_INIT;
        hash_bytes(&mut hash, body.as_bytes());
        let text = format!("{body}fnv {hash:016x}\n");
        publish(self.dir, "progress", text.as_bytes())?;
        u.manifest = text.len() as u64;
        self.last = Instant::now();
        self.protected = p.work().map(|r| r.name.clone()).collect();
        for r in self.retired.drain(..) {
            fs::remove_file(self.dir.join(r.name))?;
            u.work -= r.bytes;
        }
        Ok(())
    }
    fn retire(&mut self, group: Vec<Run>, u: &mut Usage) -> io::Result<()> {
        for r in group {
            if self.protected.contains(&r.name) {
                self.retired.push(r);
            } else {
                fs::remove_file(self.dir.join(r.name))?;
                u.work -= r.bytes;
            }
        }
        Ok(())
    }
}
fn load_progress<K: Key>(
    dir: &Path,
    sig: &str,
    cp: &Checkpoint,
    opt: Options,
    n: usize,
    u: &mut Usage,
) -> io::Result<Option<Progress<K>>> {
    let text = match fs::read_to_string(dir.join("progress")) {
        Ok(s) => s,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(e),
    };
    let header = text
        .lines()
        .next()
        .and_then(|s| s.strip_prefix("colorlb-progress-v1 "))
        .ok_or_else(|| invalid("bad progress header"))?;
    if parse_num::<u32>(header)? != cp.g {
        return Ok(None);
    }
    let (body, checksum) = text
        .rsplit_once("fnv ")
        .ok_or_else(|| invalid("missing progress checksum"))?;
    let mut hash = HASH_INIT;
    hash_bytes(&mut hash, body.as_bytes());
    if checksum != format!("{hash:016x}\n") {
        return Err(invalid("progress checksum mismatch"));
    }
    let mut lines = body.lines().skip(1);
    if lines.next() != Some(sig) {
        return Err(invalid("progress settings mismatch"));
    }
    let f: Vec<_> = lines.next().unwrap_or("").split_whitespace().collect();
    if f.len() != 6 {
        return Err(invalid("bad progress fields"));
    }
    let phase = match f[0] {
        "expand" => Phase::Expand,
        "compact" => Phase::Compact,
        "finish" => Phase::Finish,
        _ => return Err(invalid("bad progress phase")),
    };
    let mut p = Progress {
        phase,
        offset: parse_num(f[1])?,
        serial: parse_num(f[2])?,
        goal: parse_num(f[3])?,
        elapsed: parse_num(f[5])?,
        ..Default::default()
    };
    if f[4] != "-" {
        if f[4].len() != 2 * K::BYTES || !f[4].bytes().all(|b| b.is_ascii_hexdigit()) {
            return Err(invalid("bad range boundary"));
        }
        let bytes: Vec<u8> = (0..K::BYTES)
            .map(|i| u8::from_str_radix(&f[4][2 * i..2 * i + 2], 16).unwrap())
            .collect();
        p.through = Some(K::decode(&bytes));
    }
    let m: Vec<_> = lines.next().unwrap_or("").split_whitespace().collect();
    if m.len() != 4 {
        return Err(invalid("bad progress counters"));
    }
    u.written_keys = parse_num(m[0])?;
    u.part_bytes = parse_num(m[1])?;
    u.peak = parse_num(m[2])?;
    u.work_peak = parse_num(m[3])?;
    let mut names = HashSet::new();
    for line in lines {
        let f: Vec<_> = line.split_whitespace().collect();
        if f.len() != 4 || !names.insert(f[1]) {
            return Err(invalid("bad progress run list"));
        }
        let r = parse_record(dir, &f[1..])?;
        if f[0] == "part" {
            if r.name != layer_name(cp.g + 1, Some(p.parts.len())) {
                return Err(invalid("invalid finish part"));
            }
            p.parts.push(r);
        } else {
            let id = r
                .name
                .strip_prefix("work-part-")
                .or_else(|| r.name.strip_prefix("work-merge-"))
                .and_then(|s| s.strip_suffix(".bin"))
                .and_then(|s| s.parse::<usize>().ok());
            if !id.is_some_and(|id| id < p.serial) {
                return Err(invalid("invalid work serial"));
            }
            match f[0] {
                "input" => p.pending.push_back(r),
                "merged" => p.merged.push(r),
                _ => return Err(invalid("bad progress run kind")),
            }
        }
    }
    let source = count(&cp.layer);
    if !p.elapsed.is_finite()
        || p.elapsed < cp.elapsed
        || p.offset > source
        || (p.phase != Phase::Expand && p.offset != source)
        || (p.phase != Phase::Compact && !p.merged.is_empty())
        || (p.phase != Phase::Finish && (!p.parts.is_empty() || p.through.is_some() || p.goal))
        || (p.phase == Phase::Finish
            && (p.pending.len() > FAN_IN || p.parts.len() > FINISH_RANGES as usize))
    {
        return Err(invalid("inconsistent progress"));
    }
    for r in p.work() {
        let mut reader = RunReader::<K>::open(dir, r, opt.zip)?;
        while reader.next()?.is_some() {}
    }
    let mut parts = Sequence::<K>::open(dir, &p.parts, opt.zip, 0)?;
    let mut goal = false;
    while let Some(k) = parts.next()? {
        goal |= is_goal(&k.unpack(n), n);
        if !p.through.is_some_and(|end| k <= end) {
            return Err(invalid("part exceeds saved boundary"));
        }
    }
    if p.goal != goal {
        return Err(invalid("inconsistent progress goal"));
    }
    u.manifest = text.len() as u64;
    u.work = p.work().map(|r| r.bytes).sum();
    u.output = p.parts.iter().map(|r| r.bytes).sum();
    Ok(Some(p))
}
fn chunk_keys<K: Key>(n: usize) -> io::Result<usize> {
    let gb: f64 = std::env::var("COLORLB_MEM_GB")
        .unwrap_or_else(|_| "12".to_string())
        .parse()
        .map_err(|_| invalid("COLORLB_MEM_GB must be a positive number"))?;
    if !gb.is_finite() || gb <= 0.0 {
        return Err(invalid("COLORLB_MEM_GB must be a positive number"));
    }
    // Fixed J/D' scratch, caches and optional TT are outside the layer budget.
    // Leave 60% for them; reserve three copies for Rayon reduction/Vec growth.
    let available = gb * (1u64 << 30) as f64 * 0.4 / 3.0;
    let keys = (available / (K::BYTES * n * (n + 1)) as f64) as usize;
    if keys == 0 {
        return Err(invalid(
            "COLORLB_MEM_GB is too small for one expansion block",
        ));
    }
    Ok(keys.min(2_000_000))
}
fn expand<K: Key, const PREJ: bool>(source: &[K], n: usize, g: u32, b: u32) -> Vec<K> {
    let joint = PREJ && use_joint();
    source
        .par_iter()
        .fold(Vec::new, |mut acc, key| {
            let s = key.unpack(n);
            let mut buf = Vec::new();
            neighbors(&s, n, &mut buf);
            for t in buf {
                if g + lb(&t, n) <= b - 1
                    && (late_dprime() || !use_dprime() || g + h1(&t, n) + d3(&t, n) <= b - 1)
                {
                    let k = K::pack(&t, n);
                    if !PREJ
                        || (source.binary_search(&k).is_err() && (!joint || j_ok(&t, n, b - 1 - g)))
                    {
                        acc.push(k);
                    }
                }
            }
            acc
        })
        .reduce(Vec::new, |mut a, mut x| {
            a.append(&mut x);
            a
        })
}
struct Step<'a> {
    dir: &'a Path,
    cp: &'a Checkpoint,
    opt: Options,
    n: usize,
    b: u32,
    block: usize,
}
impl Step<'_> {
    fn generate<K: Key>(
        &self,
        p: &mut Progress<K>,
        journal: &mut Journal,
        u: &mut Usage,
    ) -> io::Result<()> {
        let mut input = Sequence::<K>::open(self.dir, &self.cp.layer, self.opt.zip, p.offset)?;
        let source_count = count(&self.cp.layer);
        loop {
            let mut source =
                Vec::with_capacity((source_count - p.offset).min(self.block as u64) as usize);
            for _ in 0..self.block {
                match input.next()? {
                    Some(k) => source.push(k),
                    None => break,
                }
            }
            if source.is_empty() {
                break;
            }
            let mut part = if self.opt.prej {
                expand::<K, true>(&source, self.n, self.cp.g + 1, self.b)
            } else {
                expand::<K, false>(&source, self.n, self.cp.g + 1, self.b)
            };
            p.offset += source.len() as u64;
            drop(source);
            part.par_sort_unstable();
            part.dedup();
            if !part.is_empty() {
                let mut writer = RunWriter::create(
                    self.dir,
                    format!("work-part-{}.bin", p.serial),
                    self.opt.zip,
                )?;
                p.serial += 1;
                for key in part {
                    writer.push(key)?;
                }
                let r = writer.finish()?;
                u.add_work(&r, true);
                p.pending.push_back(r);
            }
            journal.save(p, u)?;
        }
        p.phase = Phase::Compact;
        Ok(())
    }
}

// The pending suffix and the outputs already produced completely describe a
// merge pass. Inputs of an older published manifest live until its replacement.
fn compact<K: Key>(
    zip: bool,
    p: &mut Progress<K>,
    journal: &mut Journal,
    u: &mut Usage,
) -> io::Result<()> {
    while p.pending.len() > FAN_IN || !p.merged.is_empty() {
        let group: Vec<_> = p.pending.drain(..FAN_IN.min(p.pending.len())).collect();
        let mut merge = Merge::<K>::open(journal.dir, &group, zip, None)?;
        let mut writer =
            RunWriter::create(journal.dir, format!("work-merge-{}.bin", p.serial), zip)?;
        p.serial += 1;
        while let Some(key) = merge.next()? {
            writer.push(key)?;
        }
        let r = writer.finish()?;
        drop(merge);
        u.add_work(&r, false);
        p.merged.push(r);
        if p.pending.is_empty() {
            p.pending = std::mem::take(&mut p.merged).into();
        }
        journal.retire(group, u)?;
        journal.save(p, u)?;
    }
    p.phase = Phase::Finish;
    Ok(())
}
// 層の途中の進み具合（確定の判定を終えた候補の数と、通った数）。COLORLB_PROGRESS_SECS ごとに書き出す。
fn finish_min() -> u64 {
    static V: std::sync::OnceLock<u64> = std::sync::OnceLock::new();
    *V.get_or_init(|| std::env::var("COLORLB_FINISH_MIN").ok().and_then(|v| v.parse().ok()).unwrap_or(256))
}
static FCHECK: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
static FPASS: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
static FTOTAL: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
fn time_bucket(t: Duration) -> usize {
    match t.as_nanos() {
        0..1_000_000 => 0,
        1_000_000..=10_000_000 => 1,
        10_000_001..=100_000_000 => 2,
        100_000_001..=1_000_000_000 => 3,
        1_000_000_001..=10_000_000_000 => 4,
        _ => 5,
    }
}

fn hist_text([a, b, c, d, e, f]: [u64; 6]) -> String {
    format!("{a}/{b}/{c}/{d}/{e}/{f}")
}

struct StateHist {
    workers: Vec<[AtomicU64; 6]>,
    slow: Duration,
    // Per worker: the state being judged and when it started (for in-flight reports).
    inflight: Vec<std::sync::Mutex<Option<(Instant, u32, String)>>>,
}

impl StateHist {
    fn from_env() -> io::Result<Option<Arc<Self>>> {
        if !std::env::var("COLORLB_STATE_HIST").is_ok_and(|v| v == "1") {
            return Ok(None);
        }
        let slow = match std::env::var("COLORLB_SLOW_SECS") {
            Ok(s) => s.parse().ok().and_then(|v| Duration::try_from_secs_f64(v).ok())
                .ok_or_else(|| invalid("COLORLB_SLOW_SECS expects finite nonnegative seconds"))?,
            Err(std::env::VarError::NotPresent) => Duration::from_secs(10),
            Err(e) => return Err(invalid(e.to_string())),
        };
        let threads = rayon::current_num_threads();
        let workers = (0..threads).map(|_| Default::default()).collect();
        let inflight = (0..threads).map(|_| std::sync::Mutex::new(None)).collect();
        Ok(Some(Arc::new(Self { workers, slow, inflight })))
    }

    fn reset(&self) {
        for bin in self.workers.iter().flatten() {
            bin.store(0, Relaxed);
        }
    }

    fn counts(&self) -> [u64; 6] {
        std::array::from_fn(|i| self.workers.iter().map(|w| w[i].load(Relaxed)).sum())
    }

    fn begin(&self, s: &State, n: usize, g: u32) -> Instant {
        let start = Instant::now();
        if let Some(slot) = rayon::current_thread_index().and_then(|w| self.inflight.get(w)) {
            *slot.lock().unwrap() = Some((start, g, show(s, n)));
        }
        start
    }

    fn inflight_report(&self) {
        let now = Instant::now();
        for (w, slot) in self.inflight.iter().enumerate() {
            if let Some((start, g, text)) = &*slot.lock().unwrap() {
                let secs = now.duration_since(*start);
                if secs > self.slow {
                    eprintln!("inflight worker={w} g={g} secs={:.1} state={text}", secs.as_secs_f64());
                }
            }
        }
    }

    fn record(&self, elapsed: Duration, s: &State, n: usize, g: u32) {
        let worker = rayon::current_thread_index().unwrap_or(0);
        if let Some(slot) = self.inflight.get(worker) {
            *slot.lock().unwrap() = None;
        }
        self.workers[worker][time_bucket(elapsed)].fetch_add(1, Relaxed);
        if elapsed > self.slow {
            eprintln!("slow g={g} secs={:.9} state={}", elapsed.as_secs_f64(), show(s, n));
        }
    }
}

fn spawn_progress(t0: Instant, hist: Option<Arc<StateHist>>) {
    let secs: u64 = std::env::var("COLORLB_PROGRESS_SECS").ok().and_then(|v| v.parse().ok()).unwrap_or(0);
    if secs == 0 {
        return;
    }
    std::thread::spawn(move || loop {
        std::thread::sleep(Duration::from_secs(secs));
        let passed = FPASS.load(Relaxed);
        let (checked, suffix) = match &hist {
            Some(hist) => {
                hist.inflight_report();
                let counts = hist.counts();
                (counts.iter().sum(), format!(" hist={}", hist_text(counts)))
            }
            None => (FCHECK.load(Relaxed), String::new()),
        };
        eprintln!(
            "  progress checked={} passed={} candidates~{} {:.1}s{}",
            checked,
            passed,
            FTOTAL.load(Relaxed),
            t0.elapsed().as_secs_f64(),
            suffix
        );
    });
}
// Called on a candidate that already passed the expansion and deduplication stages.
fn finish_decision(t: &State, n: usize, b: u32, g: u32) -> (bool, bool) {
    let thr = b - 1 - g;
    let pass = (use_joint() || !(late_dprime() && use_dprime()) || h1(t, n) + d3(t, n) <= thr)
        && (!use_joint() || (j_ok(t, n, thr) && (!use_j1g(g as usize) || j1_ok(t, n, thr))));
    (pass, pass && is_goal(t, n))
}

fn filter_batch<K: Key>(
    batch: &mut Vec<K>,
    writer: &mut RunWriter<K>,
    n: usize,
    b: u32,
    g: u32,
    goal: &mut bool,
    hist: Option<&StateHist>,
) -> io::Result<()> {
    let count_pass = |decision: (bool, bool)| {
        if decision.0 {
            FPASS.fetch_add(1, Relaxed);
        }
        decision
    };
    let accepted: Vec<_> = if let Some(hist) = hist {
        batch.par_iter().map(|key| {
            let state = key.unpack(n);
            let start = hist.begin(&state, n, g);
            let decision = finish_decision(&state, n, b, g);
            hist.record(start.elapsed(), &state, n, g);
            count_pass(decision)
        }).collect()
    } else {
        batch.par_iter().map(|key| {
            let decision = finish_decision(&key.unpack(n), n, b, g);
            FCHECK.fetch_add(1, Relaxed);
            count_pass(decision)
        }).collect()
    };
    for (key, (pass, hit)) in batch.drain(..).zip(accepted) {
        if pass {
            writer.push(key)?;
            *goal |= hit;
        }
    }
    Ok(())
}
impl Step<'_> {
    fn finish_layer<K: Key>(
        &self,
        p: &mut Progress<K>,
        journal: &mut Journal,
        u: &mut Usage,
        hist: Option<&StateHist>,
    ) -> io::Result<()> {
        let zip = self.opt.zip;
        let split = self.opt.save.is_some();
        let g = self.cp.g + 1;
        let runs = p.pending.make_contiguous();
        {
            use std::sync::atomic::Ordering::Relaxed;
            FCHECK.store(0, Relaxed);
            FPASS.store(0, Relaxed);
            FTOTAL.store(count(runs), Relaxed);
            if let Some(hist) = hist {
                hist.reset();
            }
        }
        // Rank ranges on the sorted, unique candidate stream. The sum of input
        // counts bounds its length, so this produces at most FINISH_RANGES parts.
        let range = if split {
            count(runs).div_ceil(FINISH_RANGES).max(finish_min())
        } else {
            u64::MAX
        };
        let mut merge = Merge::<K>::open(self.dir, runs, zip, p.through)?;
        let mut candidate = merge.next()?;
        let mut prev = Sequence::<K>::open(self.dir, &self.cp.prev, zip, 0)?;
        let mut source = Sequence::<K>::open(self.dir, &self.cp.layer, zip, 0)?;
        prev.after = p.through;
        source.after = p.through;
        let mut a = prev.next()?;
        let mut b = source.next()?;
        let mut batch = Vec::new();
        // 区画と束が小さいと、区画の終わりごとに一番遅い判定を全スレッドが待つ。COLORLB_FINISH_MIN で大きくできる。
        let batch_size = self.block.clamp(1, 65_536).max(finish_min().min(range) as usize);
        while candidate.is_some() || p.parts.is_empty() {
            let mut writer = RunWriter::<K>::create(
                self.dir,
                layer_name(g, split.then_some(p.parts.len())),
                zip,
            )?;
            let mut processed = 0;
            while let Some(k) = candidate {
                while a.is_some_and(|x| x < k) {
                    a = prev.next()?;
                }
                while b.is_some_and(|x| x < k) {
                    b = source.next()?;
                }
                if a != Some(k) && b != Some(k) {
                    batch.push(k);
                    if batch.len() == batch_size {
                        filter_batch(&mut batch, &mut writer, self.n, self.b, g, &mut p.goal, hist)?;
                    }
                }
                p.through = Some(k);
                processed += 1;
                candidate = merge.next()?;
                if processed == range {
                    break;
                }
            }
            if !batch.is_empty() {
                filter_batch(&mut batch, &mut writer, self.n, self.b, g, &mut p.goal, hist)?;
            }
            let part = writer.finish()?;
            u.output += part.bytes;
            u.observe(0);
            p.parts.push(part);
            journal.save(p, u)?;
        }
        while prev.next()?.is_some() {}
        while source.next()?.is_some() {}
        Ok(())
    }
}
fn log_layer(cp: &Checkpoint) {
    use std::sync::atomic::Ordering::Relaxed;
    eprintln!("g={} layer={} total={} {:.1}s J呼び出し {} 計算 {} 計 {:.1}s 節点 {} 通過 {} {:.1}s 近道 {}{}",
        cp.g, count(&cp.layer), cp.total, cp.elapsed, JLOOK.load(Relaxed), JCALLS.load(Relaxed),
        JNANOS.load(Relaxed) as f64 / 1e9, JNODES.load(Relaxed), JACC.load(Relaxed),
        JACCNS.load(Relaxed) as f64 / 1e9, JQUICK.load(Relaxed), j1_log_suffix());
}
fn prove_disk<K: Key>(dir: &Path, n: usize, b: u32, opt: Options) -> io::Result<()> {
    use std::sync::atomic::Ordering::Relaxed;
    if b == 0 {
        return Err(invalid("disk prove needs B >= 1"));
    }
    let t0 = Instant::now();
    let hist = StateHist::from_env()?;
    spawn_progress(t0, hist.clone());
    let block = chunk_keys::<K>(n)?;
    fs::create_dir_all(dir)?;
    let lock = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(dir.join("lock"))?;
    lock.try_lock()
        .map_err(|e| io::Error::other(format!("disk directory is already locked: {e}")))?;
    let sig = signature(n, b, K::BYTES, opt);
    let resume = std::env::var("COLORLB_RESUME").is_ok_and(|v| v == "1");
    let s0 = canon(&initial(n), n + 1);
    assert_eq!(K::pack(&s0, n).unpack(n), s0);
    if n <= 6 && lb(&s0, n) > b - 1 && !resume {
        println!(
            "N={n} B={b}: 初期状態で h+D={} > {} → T ≥ {b}",
            lb(&s0, n),
            b - 1
        );
        return Ok(());
    }
    if n >= 7 {
        let lb0 = h1(&s0, n) + d2(&s0, n).max(if use_dprime() { d3(&s0, n) } else { 0 });
        println!("N={n} B={b}: 初期状態の下界 {lb0}");
    }
    let mut cp = if resume {
        load_checkpoint::<K>(dir, &sig, b, n, opt)?
    } else {
        if fs::read_dir(dir)?.any(|e| e.map_or(true, |e| e.file_name() != "lock")) {
            return Err(invalid(
                "disk directory is not empty; use COLORLB_RESUME=1 or a new directory",
            ));
        }
        let mut writer = RunWriter::create(dir, layer_name(0, opt.save.map(|_| 0)), opt.zip)?;
        writer.push(K::pack(&s0, n))?;
        let cp = Checkpoint {
            g: 0,
            total: 1,
            elapsed: 0.,
            status: if b == 1 { "exhausted" } else { "running" }.into(),
            prev: Vec::new(),
            layer: vec![writer.finish()?],
        };
        save_checkpoint(dir, &sig, &cp)?;
        cp
    };
    let mut checkpoint_bytes = fs::metadata(dir.join("checkpoint"))?.len();
    let mut usage = Usage::default();
    let mut saved = if resume && opt.save.is_some() && cp.status == "running" {
        load_progress::<K>(dir, &sig, &cp, opt, n, &mut usage)?
    } else {
        None
    };
    cleanup(dir, &cp, saved.as_ref())?;
    eprintln!(
        "disk block={block} key_bytes={} memory_gb={} resume={resume}",
        K::BYTES,
        std::env::var("COLORLB_MEM_GB").unwrap_or_else(|_| "12".into())
    );
    let prior_elapsed = saved.as_ref().map_or(cp.elapsed, |p| p.elapsed);
    if resume {
        eprintln!(
            "disk resumed g={} layer={} total={}",
            cp.g,
            count(&cp.layer),
            cp.total
        );
        if let Some(p) = &saved {
            eprintln!(
                "disk progress resumed g={} phase={} offset={} serial={} parts={}",
                cp.g,
                p.phase.name(),
                p.offset,
                p.serial,
                p.parts.len()
            );
        }
    }
    while cp.status == "running" {
        let layer_start = Instant::now();
        let mut p = saved.take().unwrap_or_default();
        let mut journal = Journal {
            dir,
            sig: &sig,
            g: cp.g,
            interval: opt.save,
            start: t0,
            prior_elapsed,
            last: layer_start,
            protected: p.work().map(|r| r.name.clone()).collect(),
            retired: Vec::new(),
        };
        usage.base = checkpoint_bytes
            + cp.prev
                .iter()
                .chain(&cp.layer)
                .map(|r| r.bytes)
                .sum::<u64>();
        usage.observe(0);
        let step = Step {
            dir,
            cp: &cp,
            opt,
            n,
            b,
            block,
        };
        if p.phase == Phase::Expand {
            step.generate(&mut p, &mut journal, &mut usage)?;
        }
        if p.phase == Phase::Compact {
            compact(opt.zip, &mut p, &mut journal, &mut usage)?;
        }
        let looks = JLOOK.load(Relaxed);
        let calcs = JCALLS.load(Relaxed);
        step.finish_layer(&mut p, &mut journal, &mut usage, hist.as_deref())?;
        let g = cp.g + 1;
        let size = count(&p.parts);
        cp = Checkpoint {
            g,
            total: cp.total + if p.goal { 0 } else { size },
            elapsed: prior_elapsed + t0.elapsed().as_secs_f64(),
            status: if p.goal {
                "goal"
            } else if size == 0 || g == b - 1 {
                "exhausted"
            } else {
                "running"
            }
            .into(),
            prev: cp.layer,
            layer: p.parts,
        };
        checkpoint_bytes = save_checkpoint(dir, &sig, &cp)?;
        usage.observe(checkpoint_bytes);
        cleanup::<K>(dir, &cp, None)?;
        if !p.goal {
            log_layer(&cp);
        }
        eprintln!("disk peak_bytes={} written_keys={} g={g} part_bytes={} work_peak_bytes={} layer_bytes={} layer_keys={size} layer_ms={} finish_j_look={} finish_j_calc={}",
            usage.peak,usage.written_keys,usage.part_bytes,usage.work_peak,usage.output,layer_start.elapsed().as_millis(),
            JLOOK.load(Relaxed)-looks,JCALLS.load(Relaxed)-calcs);
        usage = Usage::default();
    }
    if cp.status == "goal" {
        println!("N={n} B={b}: {} 手で完成に届いた → T ≤ {}", cp.g, cp.g);
    } else {
        println!(
            "N={n} B={b}: {}手以内の解なし → T ≥ {b}（たどった状態 {}、{:.1}s）",
            b - 1,
            cp.total,
            cp.elapsed
        );
    }
    Ok(())
}
fn compact_words(n: usize) -> usize {
    ((n + 1) * lane_bits(n)).div_ceil(64)
}
fn v1_words(n: usize) -> io::Result<usize> {
    match n {
        2..=6 => Ok(2),
        7 | 8 => Ok(4),
        9 => Ok(5),
        10 => Ok(7),
        11 => Ok(8),
        12 => Ok(10),
        _ => Err(invalid("disk keys support 2..=12 colors")),
    }
}

enum DiskJob<'a> {
    Prove(&'a Path, Options),
    Sample(sample::Sample),
}
impl DiskJob<'_> {
    fn run<K: Key>(self, n: usize, b: u32) -> io::Result<()> {
        match self {
            Self::Prove(dir, opt) => prove_disk::<K>(dir, n, b, opt),
            Self::Sample(sample) => sample.run::<K>(n, b),
        }
    }
    fn dispatch(self, n: usize, b: u32, compact: bool) -> io::Result<()> {
        let legacy = v1_words(n)?;
        match (compact, if compact { compact_words(n) } else { legacy }) {
            (true, 1) => self.run::<Compact<1>>(n, b),
            (_, 2) => self.run::<u128>(n, b),
            (true, 3) => self.run::<Compact<3>>(n, b),
            (true, 4) => self.run::<Compact<4>>(n, b),
            (true, 5) => self.run::<Compact<5>>(n, b),
            (true, 7) => self.run::<Compact<7>>(n, b),
            (true, 8) => self.run::<Compact<8>>(n, b),
            (true, 10) => self.run::<Compact<10>>(n, b),
            (false, 4) => self.run::<[u64; 4]>(n, b),
            (false, 5) => self.run::<[u64; 5]>(n, b),
            (false, 7) => self.run::<[u64; 7]>(n, b),
            (false, 8) => self.run::<[u64; 8]>(n, b),
            (false, 10) => self.run::<[u64; 10]>(n, b),
            _ => Err(invalid("unsupported key width")),
        }
    }
}
pub(super) fn prove(dir: PathBuf, n: usize, b: u32) -> io::Result<()> {
    if dir.as_os_str().is_empty() {
        return Err(invalid("COLORLB_DISK must name a directory"));
    }
    let opt = Options::read()?;
    DiskJob::Prove(&dir, opt).dispatch(n, b, opt.compact)
}
#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};
    struct Temp(PathBuf);
    impl Temp {
        fn new() -> Self {
            static ID: AtomicUsize = AtomicUsize::new(0);
            let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("colorsort_runs");
            fs::create_dir_all(&root).unwrap();
            let p = root.join(format!(
                "unit-{}-{}",
                std::process::id(),
                ID.fetch_add(1, Ordering::Relaxed)
            ));
            fs::create_dir(&p).unwrap();
            Self(p)
        }
    }
    impl Drop for Temp {
        fn drop(&mut self) {
            fs::remove_dir_all(&self.0).unwrap();
        }
    }
    fn write<K: Key>(dir: &Path, name: &str, keys: &[K]) -> Run {
        let mut w = RunWriter::create(dir, name.to_string(), false).unwrap();
        for &key in keys {
            w.push(key).unwrap();
        }
        w.finish().unwrap()
    }

    #[test]
    fn state_time_bucket_boundaries() {
        for (ns, bin) in [
            (0, 0), (999_999, 0), (1_000_000, 1), (10_000_000, 1),
            (10_000_001, 2), (100_000_000, 2), (100_000_001, 3),
            (1_000_000_000, 3), (1_000_000_001, 4), (10_000_000_000, 4),
            (10_000_000_001, 5),
        ] {
            assert_eq!(time_bucket(Duration::from_nanos(ns)), bin);
        }
    }

    #[test]
    fn sample_reservoir_is_repeatable_unique_and_checks_the_whole_run() {
        let dir = Temp::new();
        let mut previous = None;
        for zip in [false, true] {
            let mut w = RunWriter::create(&dir.0, "layer-2.bin".into(), zip).unwrap();
            for key in 0..100u128 {
                w.push(key).unwrap();
            }
            let run = w.finish().unwrap();
            let take = |k| sample::reservoir(RunReader::<u128>::open(&dir.0, &run, zip)?, k);
            let keys = take(17).unwrap();
            assert_eq!(keys.len(), 17);
            assert_eq!(keys.iter().collect::<HashSet<_>>().len(), 17);
            assert_eq!(keys, take(17).unwrap());
            if let Some(raw) = previous {
                assert_eq!(keys, raw);
            }
            previous = Some(keys);
            assert_eq!(take(105).unwrap(), (0..100).collect::<Vec<_>>());
            assert!(take(0).unwrap().is_empty());
            let path = dir.0.join(&run.name);
            let mut damaged = fs::read(&path).unwrap();
            // Damage the final key/delta (before any zip index).
            let pos = damaged.len() - 1 - if zip { 8 } else { 0 };
            damaged[pos] ^= 1;
            fs::write(path, damaged).unwrap();
            assert!(take(0).is_err());
        }
    }

    #[test]
    fn sample_reads_compact_zipped_part_with_same_width_as_v1() {
        let dir = Temp::new();
        let n = 8;
        let name = layer_name(0, Some(0));
        let mut w = RunWriter::create(&dir.0, name.clone(), true).unwrap();
        w.push(Compact::<4>::pack(&initial(n), n)).unwrap();
        w.finish().unwrap();
        let opt = Options { zip: true, compact: true, ..Options::default() };
        fs::write(dir.0.join("checkpoint"), signature(n, 2, 32, opt)).unwrap();
        let mut args = ["8".into(), "2".into(), dir.0.join(name).to_str().unwrap().into(), "1".into()];
        sample(&args).unwrap();
        args[0] = "7".into();
        assert!(sample(&args).is_err());
    }
    #[test]
    fn external_merge_duplicates_empty_and_multi_pass() {
        let dir = Temp::new();
        let mut runs = vec![write::<u128>(&dir.0, "work-empty.bin", &[])];
        for i in 0..70 {
            runs.push(write(
                &dir.0,
                &format!("work-{i}.bin"),
                &[i as u128, 100 + i as u128, 1000],
            ));
        }
        let mut u = Usage::default();
        for r in &runs {
            u.add_work(r, true);
        }
        let mut p = Progress::<u128> {
            pending: runs.into(),
            ..Default::default()
        };
        let mut journal = Journal {
            dir: &dir.0,
            sig: "test",
            g: 0,
            interval: None,
            start: Instant::now(),
            prior_elapsed: 0.,
            last: Instant::now(),
            protected: HashSet::new(),
            retired: vec![],
        };
        compact(false, &mut p, &mut journal, &mut u).unwrap();
        assert!(p.pending.len() <= FAN_IN);
        let mut m = Merge::<u128>::open(&dir.0, p.pending.make_contiguous(), false, None).unwrap();
        let mut actual = Vec::new();
        while let Some(k) = m.next().unwrap() {
            actual.push(k);
        }
        let expected: Vec<_> = (0..70)
            .chain(100..170)
            .chain([1000])
            .map(|k| k as u128)
            .collect();
        assert_eq!(actual, expected);
    }
    fn key_width<const W: usize>() {
        let dir = Temp::new();
        let mut a = [0u64; W];
        let mut b = [0u64; W];
        a[W - 1] = u64::MAX;
        b[0] = 1;
        let r = write(&dir.0, "keys.bin", &[a, b, [u64::MAX; W]]);
        let mut reader = RunReader::<[u64; W]>::open(&dir.0, &r, false).unwrap();
        assert_eq!(reader.next().unwrap(), Some(a));
        assert_eq!(reader.next().unwrap(), Some(b));
        assert_eq!(reader.next().unwrap(), Some([u64::MAX; W]));
        assert!(reader.next().unwrap().is_none());
    }
    #[test]
    fn all_array_widths_preserve_rust_key_order() {
        key_width::<4>();
        key_width::<5>();
        key_width::<7>();
        key_width::<8>();
        key_width::<10>();
    }
    fn reachable_roundtrip<K: Key>(n: usize) {
        let mut seed = 314159265u64 + n as u64;
        let mut s = canon(&initial(n), n + 1);
        let mut moves = vec![];
        for _ in 0..1024 {
            let key = K::pack(&s, n);
            assert_eq!(key.unpack(n), s);
            let mut bytes = vec![0; K::BYTES];
            key.encode(&mut bytes);
            assert!(K::decode(&bytes) == key);
            neighbors(&s, n, &mut moves);
            seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1);
            s = moves[(seed >> 32) as usize % moves.len()];
        }
    }
    #[test]
    fn compact_roundtrip_on_reachable_states_and_minimal_width() {
        assert_eq!(
            (2..=12).map(compact_words).collect::<Vec<_>>(),
            [1, 1, 1, 2, 2, 3, 4, 5, 7, 8, 10]
        );
        reachable_roundtrip::<u128>(5);
        reachable_roundtrip::<u128>(6);
        reachable_roundtrip::<Compact<3>>(7);
        reachable_roundtrip::<Compact<4>>(8);
        reachable_roundtrip::<Compact<5>>(9);
        let dir = Temp::new();
        for (zip, expected) in [(false, 56), (true, 64)] {
            let mut w = RunWriter::create(&dir.0, "initial.bin".into(), zip).unwrap();
            w.push(Compact::<3>::pack(&canon(&initial(7), 8), 7))
                .unwrap();
            let r = w.finish().unwrap();
            assert_eq!(fs::metadata(dir.0.join(r.name)).unwrap().len(), expected);
        }
    }
    #[test]
    fn zip_deltas_full_width_borrows_and_canonical_encoding() {
        let dir = Temp::new();
        let mut keys = vec![[0u64; 10]];
        for i in (0..10).rev() {
            for value in [1, 127, 128, 1 << 48, 1 << 63, u64::MAX] {
                let mut key = [0; 10];
                key[i] = value;
                keys.push(key);
            }
        }
        keys.push([u64::MAX; 10]);
        let raw = write(&dir.0, "plain.bin", &keys);
        let mut zip = RunWriter::create(&dir.0, "zip.bin".into(), true).unwrap();
        for &k in &keys {
            zip.push(k).unwrap();
        }
        let run = zip.finish().unwrap();
        assert_eq!(raw.hash, run.hash);
        let mut reader = RunReader::open(&dir.0, &run, true).unwrap();
        for k in keys {
            assert_eq!(reader.next().unwrap(), Some(k));
        }
        assert_eq!(reader.next().unwrap(), None);
        let mut bytes = vec![];
        write_delta(&mut bytes, &[0; 16], &(1u128 << 48).to_le_bytes()).unwrap();
        assert_eq!(bytes, [128, 128, 128, 128, 128, 128, 64]);
        for data in [&[128, 0][..], &[255, 2], &[128, 128], &[0], &[1]] {
            assert!(read_delta(&mut &data[..], &mut [255]).is_err());
        }
    }
    #[test]
    fn zip_index_seek_and_corruption_detection() {
        let dir = Temp::new();
        let size = ZIP_BLOCK * 2 + 5;
        for zip in [false, true] {
            let mut w = RunWriter::create(&dir.0, "keys.bin".into(), zip).unwrap();
            for i in 0..size {
                w.push(i as u128 * 3 + 1).unwrap();
            }
            let r = w.finish().unwrap();
            assert_eq!(r.bytes, fs::metadata(dir.0.join(&r.name)).unwrap().len());
            for i in [
                0,
                1,
                ZIP_BLOCK - 1,
                ZIP_BLOCK,
                ZIP_BLOCK + 1,
                size - 1,
                size,
            ] {
                let mut read = RunReader::<u128>::open(&dir.0, &r, zip).unwrap();
                read.seek_verified(i).unwrap();
                assert_eq!(
                    read.next().unwrap(),
                    (i < size).then_some(i as u128 * 3 + 1)
                );
                let mut read = RunReader::<u128>::open(&dir.0, &r, zip).unwrap();
                assert_eq!(
                    read.first_after(Some(i as u128 * 3)).unwrap(),
                    (i < size).then_some(i as u128 * 3 + 1)
                );
            }
            let mut read = RunReader::<u128>::open(&dir.0, &r, zip).unwrap();
            assert_eq!(read.first_after(Some(1)).unwrap(), Some(4));
            if zip {
                let path = dir.0.join(&r.name);
                let good = fs::read(&path).unwrap();
                let check = || -> io::Result<()> {
                    let mut rd = RunReader::<u128>::open(&dir.0, &r, true)?;
                    while rd.next()?.is_some() {}
                    Ok(())
                };
                check().unwrap();
                let mut bad = good.clone();
                // Shift just the second index entry, preserving monotonicity.
                let i = bad.len() - 16;
                bad[i] ^= 1;
                fs::write(&path, bad).unwrap();
                assert!(check().is_err());
                let mut bad = good.clone();
                bad[HEADER as usize + 16] ^= 1;
                fs::write(&path, bad).unwrap();
                assert!(check().is_err());
                fs::write(&path, &good[..good.len() - 1]).unwrap();
                assert!(check().is_err());
            }
        }
        let empty = RunWriter::<u128>::create(&dir.0, "empty.bin".into(), true)
            .unwrap()
            .finish()
            .unwrap();
        assert_eq!(empty.bytes, HEADER);
        assert_eq!(
            RunReader::<u128>::open(&dir.0, &empty, true)
                .unwrap()
                .next()
                .unwrap(),
            None
        );
    }
    #[test]
    fn layer_parts_respect_order_even_across_empty_parts() {
        let dir = Temp::new();
        let runs = [
            write(&dir.0, "a.bin", &[3u128, 8]),
            write(&dir.0, "b.bin", &[] as &[u128]),
            write(&dir.0, "c.bin", &[7u128, 11]),
        ];
        let mut reader = Sequence::<u128>::open(&dir.0, &runs, false, 0).unwrap();
        assert_eq!(reader.next().unwrap(), Some(3));
        assert_eq!(reader.next().unwrap(), Some(8));
        assert!(reader.next().is_err());
    }
    #[test]
    fn checkpoint_roundtrip_and_orphan_cleanup() {
        let dir = Temp::new();
        let prev = write(&dir.0, "layer-3.bin", &[1u128, 2]);
        let layer = write(&dir.0, "layer-4.bin", &[3u128, 4, 5]);
        let cp = Checkpoint {
            g: 4,
            total: 10,
            elapsed: 1.25,
            status: "running".to_string(),
            prev: vec![prev],
            layer: vec![layer],
        };
        save_checkpoint(&dir.0, "test", &cp).unwrap();
        fs::write(dir.0.join("checkpoint.tmp"), "interrupted").unwrap();
        fs::write(dir.0.join("layer-5.bin.tmp"), "interrupted").unwrap();
        fs::write(dir.0.join("layer-2.bin"), "obsolete").unwrap();
        fs::write(dir.0.join("work-part-0.bin"), "interrupted").unwrap();
        let loaded = load_checkpoint::<u128>(&dir.0, "test", 20, 3, Options::default()).unwrap();
        assert_eq!((loaded.g, loaded.total, loaded.elapsed), (4, 10, 1.25));
        cleanup::<u128>(&dir.0, &loaded, None).unwrap();
        assert_eq!(fs::read_dir(&dir.0).unwrap().count(), 3);
        assert!(load_checkpoint::<u128>(&dir.0, "other", 20, 3, Options::default()).is_err());
    }
    #[test]
    fn merge_does_not_delete_last_published_inputs_between_saves() {
        let dir = Temp::new();
        let layer = write(
            &dir.0,
            "layer-0.part-0.bin",
            &[u128::pack(&canon(&initial(5), 6), 5)],
        );
        let cp = Checkpoint {
            g: 0,
            total: 1,
            elapsed: 0.,
            status: "running".into(),
            prev: vec![],
            layer: vec![layer],
        };
        let opt = Options {
            save: Some(Duration::ZERO),
            ..Default::default()
        };
        let mut p = Progress::<u128> {
            offset: 1,
            ..Default::default()
        };
        let mut u = Usage::default();
        for i in 0..FAN_IN * 2 + 1 {
            let r = write(&dir.0, &format!("work-part-{i}.bin"), &[i as u128, 1000]);
            u.add_work(&r, true);
            p.pending.push_back(r);
            p.serial += 1;
        }
        let mut j = Journal {
            dir: &dir.0,
            sig: "test",
            g: 0,
            interval: opt.save,
            start: Instant::now(),
            prior_elapsed: 0.,
            last: Instant::now(),
            protected: HashSet::new(),
            retired: vec![],
        };
        j.save(&p, &mut u).unwrap();
        j.interval = Some(Duration::from_secs(3600));
        p.phase = Phase::Compact;
        compact(false, &mut p, &mut j, &mut u).unwrap();
        let old = load_progress::<u128>(&dir.0, "test", &cp, opt, 5, &mut Usage::default())
            .unwrap()
            .unwrap();
        assert!(old.phase == Phase::Expand);
        assert_eq!(old.pending.len(), FAN_IN * 2 + 1);
        j.interval = Some(Duration::ZERO);
        j.save(&p, &mut u).unwrap();
        for r in old.pending {
            assert!(!dir.0.join(r.name).exists());
        }
        let new = load_progress::<u128>(&dir.0, "test", &cp, opt, 5, &mut Usage::default())
            .unwrap()
            .unwrap();
        assert!(new.phase == Phase::Finish);
        assert_eq!(new.pending.len(), 3);
    }

    #[test]
    fn truncated_and_corrupted_runs_cannot_resume() {
        let dir = Temp::new();
        let layer = write(&dir.0, "layer-0.bin", &[1u128, 3, 5]);
        let cp = Checkpoint {
            g: 0,
            total: 3,
            elapsed: 0.0,
            status: "running".to_string(),
            prev: vec![],
            layer: vec![layer.clone()],
        };
        save_checkpoint(&dir.0, "test", &cp).unwrap();
        let path = dir.0.join(&layer.name);
        let original = fs::read(&path).unwrap();
        fs::write(&path, &original[..original.len() - 1]).unwrap();
        assert!(load_checkpoint::<u128>(&dir.0, "test", 20, 3, Options::default()).is_err());
        let mut corrupt = original;
        corrupt[HEADER as usize] ^= 1;
        fs::write(&path, corrupt).unwrap();
        assert!(load_checkpoint::<u128>(&dir.0, "test", 20, 3, Options::default()).is_err());
    }
    #[test]
    fn writer_rejects_duplicates_and_out_of_order_keys() {
        let dir = Temp::new();
        let mut w = RunWriter::create(&dir.0, "bad.bin".to_string(), false).unwrap();
        w.push(10u128).unwrap();
        assert!(w.push(10).is_err());
        assert!(w.push(9).is_err());
    }
    #[test]
    fn lock_rejects_second_writer_and_releases_on_close() {
        let dir = Temp::new();
        let path = dir.0.join("lock");
        let a = File::create(&path).unwrap();
        let b = File::open(&path).unwrap();
        a.try_lock().unwrap();
        assert!(b.try_lock().is_err());
        drop(a);
        b.try_lock().unwrap();
    }
}
