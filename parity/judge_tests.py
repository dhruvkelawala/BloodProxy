"""The judge's own rules about waits, where a mistake would hide a difference. Run it on its own."""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from judge import differences, near

R, S = "client.0.headers.retry-after", "client.0.body.error.message"
said = lambda t: f"rate limited (retry after {t})"
for at, a, b, claude, want in [
    (R, "3600", "3599", False, True), (R, "1", "30", False, False), (R, "1", "30", True, True), (R, "3601", "3630", True, True), (R, "1", "3600", True, False), (R, "5", "(absent)", True, False),
    (S, said("1s"), said("1h0m0s"), False, False), (S, said("1s"), said("1h0m0s"), True, False), (S, said("2m0s"), said("2m29s"), True, True), (S, said("2m0s"), said("2m29s"), False, False), (S, said("59m59s"), said("1h0m0s"), False, True),
    ("client.0.body.error.reset_time", "1h0m0s", "59m59s", False, True), ("client.0.body.error.reset_time", "1h0m0s", "1s", True, False), ("client.0.body.error.reset_time", "1h0m0s", "soon", True, False),
    (S, said("1s"), "something else", True, False), (S, "no wait", "no wait at all", True, False),
    ("client.0.body.error.reset_seconds", 100, 101, False, True), ("client.0.body.error.reset_seconds", 100, 129, False, False), ("client.0.body.error.reset_seconds", True, 2, True, False),
]: assert near(at, a, b, claude) is want, (at, a, b, claude)
assert list(differences({"a": [1, {"b": 2}]}, {"a": [1, {"b": 3}]})) == [("a[1].b", 2, 3)]
assert list(differences({"a": 1}, {})) == [("a", 1, "(absent)")]
print("the judge tells waits apart")
