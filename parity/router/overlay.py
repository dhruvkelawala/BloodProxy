"""Writes the overlay that puts Blood's answers in place of Go's functions.

A Go file is never edited. A copy of it has the replaced functions renamed (`F` to `goF`), and a shim
file beside it holds functions of the original names that ask Blood. Everything else stays Go's.

    overlay.py SRC WORK PART...     PART is session, auth, authshim, client, executor or loop; prints the overlay file's path
"""
import json, pathlib, re, sys

here = pathlib.Path(__file__).parent
src, work = map(pathlib.Path, sys.argv[1:3])
parts = sys.argv[3:]
work.mkdir(parents=True, exist_ok=True)
replace = {}


def rename(rel, names, extra=()):
    path = src / rel
    text = pathlib.Path(replace.get(str(path), path)).read_text()
    for name in names:
        receiver, _, func = name.rpartition(".")
        pattern = rf"(?m)^func (\([a-zA-Z]+ \*?{re.escape(receiver)}\) ){re.escape(func)}\(" if receiver else rf"(?m)^func {re.escape(func)}([\(\[])"
        text, n = re.subn(pattern, lambda m: f"func {m.group(1)}go{func}(" if receiver else f"func go{func}{m.group(1)}", text)
        if n != 1:
            sys.exit(f"{rel}: {n} definitions of {name}")
    for old, new in extra:
        if text.count(old) != 1:
            sys.exit(f"{rel}: {text.count(old)} places for {old!r}")
        text = text.replace(old, new)
    out = work / rel.replace("/", "@")
    out.write_text(text)
    replace[str(path)] = str(out)


def add(package_dir, package, shim, name=None):
    text = (here / "go" / shim).read_text().replace("package PKG", f"package {package}")
    name = name or shim.removesuffix(".txt")
    out = work / f"{package}@{name}"
    out.write_text(text)
    replace[str(src / package_dir / f"blood_{name}")] = str(out)


session, auth = "sdk/cliproxy/session", "sdk/cliproxy/auth"
if "session" in parts:
    rename(f"{session}/info.go", ["ExtractSessionInfo", "IsVerifiedAntigravityFNVAlias", "BoundSessionIdentity"])
    rename(f"{session}/identity.go", ["DeriveID", "NormalizeExplicitID", "ClaudeMetadataSessionID"])
    rename(f"{session}/lcp.go", ["FastTurnFingerprint", "ExtractCanonicalTurns"] + ["MerklePrefixMatcher." + f for f in [
        "MatchFingerprintsWithContext", "PeekFingerprintsWithContext", "MarkCrossAccountFingerprints", "MarkCrossAccountSession", "CurrentGeneration",
        "bindFingerprintsWithSessionIDGuarded", "touchFingerprintsWithSessionIDGuarded", "RemoveFingerprintsBefore", "UnbindSessionBefore",
        "InvalidateAuthCount", "InvalidateAuthWhere", "InvalidateSessions", "ReleasedHistory", "LookupSession", "peekLatestSessionBinding", "Clear"]],
        [("type MerklePrefixMatcher struct {", "type MerklePrefixMatcher struct {\n\tbloodOps []bloodOp")])
    add(session, "session", "bridge.go.txt")
    add(session, "session", "session_shim.go.txt")
    add(session, "session", "session_differential_test.go.txt")
if "auth" in parts:
    add(auth, "auth", "bridge.go.txt")
    add(auth, "auth", "auth_shape.go.txt")
    for f in ("account", "fault", "affinity", "words", "small"):
        add(auth, "auth", f"auth_{f}_test.go.txt")
if "authshim" in parts:
    rename(f"{auth}/conductor_cooldown.go", ["shouldSkipCredentialCooldown", "isModelSupportResultError", "isCloudflareChallengeResultError", "isInvalidGrantResultError", "isCreditBalanceTooLowResultError", "isRequestScopedResultError",
        "isRefreshClearableCredentialError", "isConnectionLifecycleResultError", "isTransientTransportResultError", "isTOSViolationResultError", "applyCredentialResult"])
    rename(f"{auth}/conductor_continuity.go", ["isQuotaCooldownResultError"])
    rename(f"{auth}/antigravity_attempt.go", ["isNonForcedAntigravityCapacity503ResultError"])
    rename(f"{auth}/conductor_request_scoped_errors.go", ["MatchRequestScopedErrorRules"])
    rename(f"{auth}/selector.go", ["shouldRebindSessionAffinityOnError", "ExtractUpstreamErrorSummary", "isAuthBlockedForModelWithOptions", "isAuthBlockedByQuotaOrAuthForModel"])
    rename(f"{auth}/conductor_selection.go", ["retryRoundAvailabilityForAuthForRequest", "hasLiveQuotaCooldown", "hasTransientZeroWaitEligibility"])
    rename(f"{auth}/credential_snapshot.go", ["ResetCredentialQuota"])
    rename(f"{auth}/conductor_refresh.go", ["ApplyCredentialRefreshFailure"])
    rename(f"{auth}/oauth_model_alias.go", ["resolveUpstreamModelFromAliases"])
    add(auth, "auth", "bridge.go.txt")
    add(auth, "auth", "auth_shape.go.txt")
    add(auth, "auth", "auth_shim.go.txt")
if "client" in parts:
    rename("internal/clienterror/client_error.go", ["IsRequestFault", "IsItemNotPersisted"])
    add("internal/clienterror", "clienterror", "bridge.go.txt")
    add("internal/clienterror", "clienterror", "clienterror_shim.go.txt")
    rename("internal/clientprofiles/profiles.go", ["Resolve"])
    add("internal/clientprofiles", "clientprofiles", "bridge.go.txt")
    add("internal/clientprofiles", "clientprofiles", "clientprofiles_shim.go.txt")
if "loop" in parts:
    # Go waits a random moment longer between rounds. Without that both sides see the same times.
    rename(f"{auth}/conductor_selection.go", ["jitteredCooldownWait"])
    add(auth, "auth", "loop_shim.go.txt")
    add(session, "session", "loop_session.go.txt")
    add("sdk/api/handlers/claude", "claude", "bridge.go.txt")
    add("sdk/api/handlers/claude", "claude", "loop_story_test.go.txt")
if "executor" in parts:
    add("internal/runtime/executor", "executor", "bridge.go.txt")
    add("internal/runtime/executor", "executor", "executor_failure_test.go.txt")
out = work / ("overlay-" + "-".join(parts) + ".json")
out.write_text(json.dumps({"Replace": replace}, indent=1))
print(out)
