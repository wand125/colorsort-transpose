// Shortest legal solution inducing a specified J plan. Build with -DPLAN_COLORS=5 for N=5.
// Input and output are TSV. Lanes keep their physical labels throughout.
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <limits>
#include <optional>
#include <queue>
#include <sstream>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <unordered_map>
#include <vector>

#ifndef PLAN_COLORS
#define PLAN_COLORS 4
#endif
constexpr int colors = PLAN_COLORS;
static_assert(colors == 4 || colors == 5);
constexpr int width = colors + 1;
constexpr int power(int base, int exponent) {
    int value = 1;
    while (exponent-- > 0) value *= base;
    return value;
}
constexpr int lane_limit = 2 * power(colors, colors);
constexpr int lane_bits = colors == 4 ? 9 : 13;
constexpr int lane_mask = (1 << lane_bits) - 1;
using Board = std::array<int, width>;
using Path = std::vector<int>;  // move a -> b is width*a + b
using Key = std::conditional_t<colors == 4, std::uint64_t, __uint128_t>;
struct KeyHash {
    std::size_t operator()(Key key) const {
        auto high = static_cast<std::uint64_t>(static_cast<__uint128_t>(key) >> 64);
        return static_cast<std::uint64_t>(key) ^ (high * 0x9e3779b97f4a7c15ULL);
    }
};
constexpr int no_limit = std::numeric_limits<int>::max();

struct Lane {
    int height = 0, run = 0;
    std::array<int, PLAN_COLORS> colors{};  // bottom first
};

const auto lanes = [] {
    std::array<Lane, lane_limit> table{};
    for (int h = 1; h <= colors; ++h) {
        int first = power(colors, h);
        for (int code = first; code < 2 * first; ++code) {
            auto& lane = table[code];
            lane.height = h;
            int value = code;
            for (int p = h - 1; p >= 0; --p) {
                lane.colors[p] = 1 + value % colors;
                value /= colors;
            }
            while (lane.run < h && lane.colors[lane.run] == lane.colors[0])
                ++lane.run;
        }
    }
    return table;
}();

std::vector<std::string> split(const std::string& s, char sep) {
    std::istringstream in(s);
    std::vector<std::string> parts;
    for (std::string word; std::getline(in, word, sep); )
        parts.push_back(word);
    return parts;
}

struct Plan {
    Board start{}, goal{}, home{}, home_lane{}, rank{}, least_kept{}, most_kept{};
    int stages = 0;

    Plan(const std::string& board, const std::string& initial, const std::string& steps) {
        auto words = split(board, '/');
        assert(words.size() == width);
        rank.fill(-1);
        goal.fill(1);
        for (int i = 0; i < width; ++i) {
            start[i] = 1;
            if (words[i] != ".")
                for (char c : words[i]) start[i] = colors * start[i] + c - '1';
        }
        if (initial != "-")
            for (auto& s : split(initial, ',')) {
                int i = s[0] - '1';
                home[i] = s[2] - '0';
                // Only the original bottom must survive in a retained uniform lane.
                least_kept[i] = most_kept[i] = (start[i] != 1);
            }
        if (steps != "-")
            for (auto& s : split(steps, ',')) {
                int i = s[0] - '1';
                rank[i] = stages++;
                home[i] = s[2] - '0';
                if (s[1] == 'K') {
                    least_kept[i] = 1;
                    most_kept[i] = lanes[start[i]].run;
                }
            }
        for (int i = 0; i < width; ++i) {
            if (home[i]) {
                home_lane[home[i]] = i;
                for (int p = 0; p < colors; ++p)
                    goal[i] = colors * goal[i] + home[i] - 1;
            }
        }
        for (int c = 1; c <= colors; ++c) assert(home[home_lane[c]] == c);
    }
};

Key pack(const Board& board, int stage) {
    Key key = stage;
    for (int i = width - 1; i >= 0; --i) key = (key << lane_bits) | board[i];
    return key;
}

struct QueueItem {
    int f, g;
    Key key;
    bool operator<(const QueueItem& other) const {
        if (f != other.f) return f > other.f;
        if (g != other.g) return g < other.g;
        return key > other.key;
    }
};

struct Visit {
    Key parent;
    int g, move;
};

bool completed(const Board& board) {
    return std::all_of(board.begin(), board.end(), [](int code) {
        return code == 1 || (lanes[code].height == colors && lanes[code].run == colors);
    });
}

bool passes_goal(Board board, const Path& path) {
    for (size_t t = 0; t < path.size(); ++t) {
        int a = path[t] / width, b = path[t] % width;
        board[b] = colors * board[b] + board[a] % colors;
        board[a] /= colors;
        if (t + 1 < path.size() && completed(board)) return true;
    }
    return false;
}

std::optional<Path> search(const Plan& plan, const Board& kept, int cutoff, bool first_goal) {
    // Each lane contributes a lower bound on the remaining moves of its balls.
    unsigned char cost[width + 1][width][lane_limit]{};
    for (int k = 0; k <= plan.stages; ++k)
        for (int i = 0; i < width; ++i) {
            bool pending = plan.rank[i] >= k;
            for (int code = 1; code < lane_limit; ++code) {
                const Lane& lane = lanes[code];
                int settled = lane.colors[0] == plan.home[i] ? lane.run : 0;
                if (pending) settled = std::min(settled, kept[i]);
                for (int p = settled; p < lane.height; ++p) {
                    int c = lane.colors[p];
                    bool must_detour = c == plan.home[i] ||
                        (pending && plan.rank[plan.home_lane[c]] >= plan.rank[i]);
                    cost[k][i][code] += 1 + must_detour;
                }
            }
        }
    auto estimate = [&](const Board& board, int k) {
        int h = 0;
        for (int i = 0; i < width; ++i) h += cost[k][i][board[i]];
        return h;
    };

    int h0 = estimate(plan.start, 0);
    if (h0 >= cutoff) return std::nullopt;
    Key start = pack(plan.start, 0), goal = pack(plan.goal, plan.stages);
    std::priority_queue<QueueItem> queue;
    std::unordered_map<Key, Visit, KeyHash> seen;
    seen.emplace(start, Visit{start, 0, -1});
    queue.push({h0, 0, start});
    while (!queue.empty()) {
        auto [f, g, key] = queue.top();
        queue.pop();
        if (seen.at(key).g != g) continue;
        if (key == goal) {
            Path path;
            for (Key v = key; v != start; ) {
                const auto& entry = seen.at(v);
                path.push_back(entry.move);
                v = entry.parent;
            }
            std::reverse(path.begin(), path.end());
            assert(static_cast<int>(path.size()) == g);
            return path;
        }
        Board board;
        for (int i = 0; i < width; ++i) board[i] = (key >> (lane_bits * i)) & lane_mask;
        if (first_goal && completed(board)) continue;
        int k = key >> (width * lane_bits);
        for (int a = 0; a < width; ++a) {
            int x = board[a], height = lanes[x].height;
            if (height <= kept[a]) continue;
            int next = k;
            if (plan.rank[a] >= k && height == kept[a] + 1) {
                if (plan.rank[a] != k) continue;
                ++next;  // b_a leaves for the first time on this move
            }
            int prior = next == k ? f - g : estimate(board, next);
            int source_cost = prior - cost[next][a][x] + cost[next][a][x / colors];
            for (int b = 0; b < width; ++b) {
                int y = board[b];
                if (b == a || lanes[y].height == colors) continue;
                int placed = colors * y + x % colors;
                int score = g + 1 + source_cost - cost[next][b][y] + cost[next][b][placed];
                if (score >= cutoff) continue;
                auto child = key ^ (Key(x ^ (x / colors)) << (lane_bits * a))
                                 ^ (Key(y ^ placed) << (lane_bits * b))
                                 ^ (Key(k ^ next) << (width * lane_bits));
                Visit via{key, g + 1, width * a + b};
                auto [it, fresh] = seen.emplace(child, via);
                if (!fresh) {
                    if (it->second.g <= via.g) continue;
                    it->second = via;
                }
                queue.push({score, g + 1, child});
            }
        }
    }
    return std::nullopt;
}

std::optional<Path> shortest(const Plan& plan, bool first_goal = false, int cutoff = no_limit) {
    Board kept{};
    std::optional<Path> best;
    auto choose = [&](auto&& self, int i) -> void {
        if (i == width) {
            int limit = best ? static_cast<int>(best->size()) : cutoff;
            if (auto path = search(plan, kept, limit, first_goal)) best = std::move(path);
            return;
        }
        for (int s = plan.most_kept[i]; s >= plan.least_kept[i]; --s) {
            kept[i] = s;
            self(self, i + 1);
        }
    };
    choose(choose, 0);
    return best;
}

int main(int argc, char** argv) {
    if (argc != 3) throw std::runtime_error("expected input and output TSV paths");
    std::ifstream input(argv[1]);
    std::ofstream output(argv[2]);
    if (!input || !output) throw std::runtime_error("could not open plan files");
    std::string row;
    std::getline(input, row);
    output << row << "\td_plan\tpath\n";
    int count = 0;
    while (std::getline(input, row)) {
        const auto fields = split(row, '\t');
        if (fields.size() < 6) throw std::runtime_error("missing board or plan columns");
        Plan plan(fields[1], fields[4], fields[5]);
        auto path = shortest(plan);
        // Prefer an equally short witness that finishes the game for the first
        // time on its last move. The unrestricted optimum is already certified.
        if (path && passes_goal(plan.start, *path)) {
            int length = static_cast<int>(path->size());
            if (auto alternate = shortest(plan, true, length + 1)) {
                assert(static_cast<int>(alternate->size()) == length);
                path = std::move(alternate);
            }
        }
        output << row << '\t';
        if (path) {
            output << path->size() << '\t';
            for (size_t t = 0; t < path->size(); ++t) {
                int move = (*path)[t];
                if (t) output << ',';
                output << move / width + 1 << '>' << move % width + 1;
            }
        } else {
            output << "inf\t-";
        }
        output << '\n';
        if (++count % 500 == 0) {
            output.flush();
            std::cerr << "plans=" << count << '\n';
        }
    }
    if (!input.eof() || !output) throw std::runtime_error("TSV read/write failure");
    std::cerr << "completed " << count << " plans\n";
}
