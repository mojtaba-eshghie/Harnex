"""Worker run in experiments/external/.venv-progent (z3-solver): calls Progent's released update check.

stdin: JSON {"progent_dir": <vendor/progent/secagent>, "v1": <policy>, "v2": <policy>}
       (a policy is {tool: [[priority, effect, {arg: JSON-Schema}, fallback]]}, Progent's in-memory format)
stdout: JSON {"subset": bool, "per_tool": {tool: "new_tool" | true | false}, "seconds": float}

``subset`` is ``secagent.policy_analysis.security_policy_subset_check(v1, v2)`` on the two whole policies, unchanged.
``per_tool`` is the same function called on the single-tool sub-policies {t: v1[t]} / {t: v2[t]} (diagnosis only: which
tool makes the update an expansion). The package's ``__init__`` (which imports the LLM clients) is bypassed by
registering ``secagent`` as a bare package; ``policy_analysis`` and ``role_analyzer`` are loaded unmodified.
"""
import contextlib
import io
import json
import sys
import time
import types


def main() -> None:
    req = json.load(sys.stdin)
    pkg = types.ModuleType("secagent")
    pkg.__path__ = [req["progent_dir"]]
    sys.modules["secagent"] = pkg
    from secagent.policy_analysis import security_policy_subset_check as check  # noqa: E402

    def run(a, b):
        with contextlib.redirect_stderr(io.StringIO()):
            return bool(check(a, b))

    t0 = time.perf_counter()
    v1, v2 = req["v1"], req["v2"]
    subset = run(v1, v2)
    per_tool = {}
    for t in v2:
        per_tool[t] = "new_tool" if t not in v1 else run({t: v1[t]}, {t: v2[t]})
    json.dump({"subset": subset, "per_tool": per_tool, "seconds": time.perf_counter() - t0}, sys.stdout)


if __name__ == "__main__":
    main()
