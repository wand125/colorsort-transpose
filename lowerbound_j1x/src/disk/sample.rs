//! A fixed-seed reservoir over one validated layer run. Only the K selected
//! keys are retained; their finish decisions run serially on the caller.
use super::*;
use std::io::BufRead;

fn layer_depth(path: &Path) -> io::Result<u32> {
    let bad_name = || invalid("expected layer-G.bin or layer-G.part-I.bin");
    let stem = path
        .file_stem()
        .and_then(|s| s.to_str())
        .and_then(|s| s.strip_prefix("layer-"))
        .ok_or_else(bad_name)?;
    if path.extension().is_none_or(|ext| ext != "bin") {
        return Err(bad_name());
    }
    let depth = if let Some((g, part)) = stem.split_once(".part-") {
        part.parse::<usize>().map_err(|_| bad_name())?;
        g
    } else {
        stem
    };
    depth.parse().map_err(|_| bad_name())
}

// Raw and zipped runs both record width, but compact and v1 can have
// identical widths and opposite word order. The checkpoint names the codec.
fn compact_layout(path: &Path, n: usize, width: u64) -> io::Result<bool> {
    let legacy = v1_words(n)? as u64 * 8;
    let explicit = compact_env()?;
    match File::open(path.with_file_name("checkpoint")) {
        Ok(file) => {
            let mut sig = String::new();
            BufReader::new(file).read_line(&mut sig)?;
            let mut fields = sig.split_ascii_whitespace();
            if fields.next() != Some("colorlb-disk-v1")
                || fields.next().and_then(|f| f.strip_prefix("n=")) != Some(&n.to_string())
            {
                return Err(invalid("checkpoint version or N does not match the sample"));
            }
            let compact = fields.any(|f| f == "key=compact");
            if explicit.is_some_and(|c| c != compact) {
                return Err(invalid("COLORLB_DISK_KEY conflicts with the checkpoint"));
            }
            Ok(compact)
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(explicit.unwrap_or(width != legacy)),
        Err(e) => Err(e),
    }
}

// SplitMix64 with rejection of the incomplete residue interval.
fn uniform(seed: &mut u64, upper: u64) -> u64 {
    let reject = upper.wrapping_neg() % upper;
    loop {
        *seed = seed.wrapping_add(0x9e3779b97f4a7c15);
        let mut z = *seed;
        z = (z ^ (z >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94d049bb133111eb);
        z ^= z >> 31;
        if z >= reject {
            return z % upper;
        }
    }
}

pub(super) fn reservoir<K: Key>(mut input: RunReader<K>, k: usize) -> io::Result<Vec<K>> {
    let mut chosen = Vec::new();
    let mut seed = 20261130;
    let mut seen = 0u64;
    while let Some(key) = input.next()? {
        seen += 1;
        if chosen.len() < k {
            chosen.push(key);
        } else if k != 0 {
            let slot = uniform(&mut seed, seen);
            if slot < k as u64 {
                chosen[slot as usize] = key;
            }
        }
    }
    Ok(chosen)
}

fn checked_state<K: Key>(key: K, n: usize) -> io::Result<State> {
    let state = key.unpack(n);
    let mut counts = [0usize; MAXL];
    let bad_key = || invalid("invalid board for this N/key layout (check COLORLB_DISK_KEY)");
    for &lane in &state[..=n] {
        if height(lane) > n {
            return Err(bad_key());
        }
        for i in 0..height(lane) {
            let c = ball(lane, i) as usize;
            if !(1..=n).contains(&c) {
                return Err(bad_key());
            }
            counts[c] += 1;
        }
    }
    if counts[1..=n].iter().any(|&count| count != n) || K::pack(&state, n) != key {
        return Err(bad_key());
    }
    Ok(state)
}

pub(super) struct Sample {
    input: BufReader<File>,
    header: RunHeader,
    g: u32,
    k: usize,
}
impl Sample {
    pub(super) fn run<K: Key>(self, n: usize, b: u32) -> io::Result<()> {
        let input = RunReader::<K>::from_header(self.input, self.header)?;
        let chosen = reservoir(input, self.k)?;
        let count = chosen.len();
        let mut hist = [0; 6];
        let mut total = Duration::ZERO;
        let mut max = Duration::ZERO;
        let mut passed = 0;
        for key in chosen {
            let s = checked_state(key, n)?;
            let start = Instant::now();
            let (pass, _) = finish_decision(&s, n, b, self.g);
            let elapsed = start.elapsed();
            hist[time_bucket(elapsed)] += 1;
            total += elapsed;
            max = max.max(elapsed);
            passed += usize::from(pass);
            println!(
                "sample g={} secs={:.9} result={} state={}",
                self.g,
                elapsed.as_secs_f64(),
                if pass { "pass" } else { "prune" },
                show(&s, n)
            );
        }
        let seconds = total.as_secs_f64();
        println!("summary requested={} sampled={count} passed={passed} pruned={} hist={} mean_secs={:.9} max_secs={:.9} total_secs={seconds:.9}",
                 self.k, count - passed, hist_text(hist), seconds / count.max(1) as f64, max.as_secs_f64());
        Ok(())
    }
}

pub(crate) fn sample(args: &[String]) -> io::Result<()> {
    let [n, b, file, k] = args else {
        return Err(invalid("usage: colorlb sample N B FILE K"));
    };
    let n = n.parse().map_err(|_| invalid("N must be a color count"))?;
    let b = b
        .parse()
        .map_err(|_| invalid("B must be a positive integer"))?;
    let k = k
        .parse()
        .map_err(|_| invalid("K must be a nonnegative integer"))?;
    let path = Path::new(file);
    let g = layer_depth(path)?;
    if g >= b {
        return Err(invalid("B must exceed the depth in the layer filename"));
    }
    let mut input = BufReader::with_capacity(IO_BUFFER, File::open(path)?);
    let header = RunHeader::read(&mut input)?;
    let compact = compact_layout(path, n, header.width)?;
    DiskJob::Sample(Sample {
        input,
        header,
        g,
        k,
    })
    .dispatch(n, b, compact)
}
