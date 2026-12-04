from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class EntropyThemeTests(unittest.TestCase):
    def test_real_roll_with_failed_acquire_fill_and_rejection(self):
        header = ROOT / "overlays/phoenix/add/src/blackjack_theme_roll.h"
        source = r'''
#include <cassert>
#include <cstring>
#include "HEADER"
struct State { bool acquire_ok = true, fill_ok = true; uint32_t value = 6000; unsigned acquired=0, filled=0, released=0; };
struct Hooks {
    State* context;
    bool (*acquire)(State*);
    bool (*fill)(State*, uint8_t*, size_t);
    void (*release)(State*);
};
bool acquire(State* s) { ++s->acquired; return s->acquire_ok; }
bool fill(State* s, uint8_t* bytes, size_t size) { ++s->filled; assert(size == 4); std::memcpy(bytes, &s->value, size); return s->fill_ok; }
void release(State* s) { ++s->released; }
BlackjackTheme roll(State& s) { return blackjackThemeFromEntropy(Hooks{&s, acquire, fill, release}); }
void diagnostic(BlackjackTheme t) { assert(t.felt == 2 && t.back == 4); }
int main() {
    State denied; denied.acquire_ok=false; diagnostic(roll(denied));
    assert(denied.acquired == 1 && denied.filled == 0 && denied.released == 0);
    State failed; failed.fill_ok=false; diagnostic(roll(failed));
    assert(failed.filled == 1 && failed.released == 1);
    State rejected; rejected.value=0; diagnostic(roll(rejected));
    assert(rejected.filled == 3 && rejected.released == 1);
    unsigned counts[5][5]{};
    for (uint32_t i=0; i<6000; ++i) {
        State s; s.value = 6000 + i; auto t=roll(s);
        assert(validBlackjackTheme(t.felt, t.back));
        assert(!(t.felt == 2 && t.back == 4));
        assert(s.filled == 1 && s.released == 1);
        ++counts[t.felt][t.back];
    }
    assert(counts[1][2] == 4500 && counts[4][4] == 24);
    assert(counts[0][3] == 420 && counts[3][1] == 420 && counts[2][0] == 420);
    unsigned total=0; for (auto& row: counts) for (auto n: row) total += n;
    assert(total == 6000);
    for (uint8_t f=0; f<6; ++f) for (uint8_t b=0; b<6; ++b)
        assert(validBlackjackTheme(f,b) == ((f<4 && b<4) || (f==4 && b==4) || (f==2 && b==4)));
}
'''.replace("HEADER", str(header))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "test.cpp").write_text(source)
            subprocess.run([shutil.which("c++"), "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            str(path / "test.cpp"), "-o", str(path / "test")], check=True)
            subprocess.run([str(path / "test")], check=True)

    def test_rust_handoff_accepts_diagnostic_and_rejects_damaged_records(self):
        source = ROOT / "overlays/blackjack/add/firmware/src/theme_handoff.rs"
        rustc = shutil.which("rustc") or str(Path.home() / ".cargo/bin/rustc")
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "test"
            subprocess.run([rustc, "--edition=2024", "--test", str(source), "-o", str(target)], check=True)
            subprocess.run([str(target)], check=True)


if __name__ == "__main__":
    unittest.main()
