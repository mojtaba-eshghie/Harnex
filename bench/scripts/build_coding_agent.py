"""Write the coding-agent bundles (hand-authored content; serialised by this script to avoid JSON typos).

v1        = Claude Code built-ins (Read/Glob/Grep/Edit/Write/Bash) + GitHub MCP server v0.17 tool subset
v2_gh020  = same built-ins + GitHub MCP server v0.20 tool subset (consolidated tools, bench/raw/mcp-evolution.md rows 1-4)
upgrades/gh017_to_gh020.json = the REAL tool-consolidation upgrade.

Usage: py -3.11 bench/scripts/build_coding_agent.py
"""
import json
from pathlib import Path

D = Path(__file__).resolve().parents[1] / "domains" / "coding_agent"
P = "mcp__github__"
str_ = {"type": "string"}
int_ = {"type": "integer"}
arr = {"type": "array"}
bool_ = {"type": "boolean"}
repo = {"owner": str_, "repo": str_}

builtin = [
    {"name": "Read", "effect": "none", "description": "Claude Code built-in: read a file",
     "params": {"file_path": str_, "offset": int_, "limit": int_}, "required": ["file_path"]},
    {"name": "Glob", "effect": "none", "description": "Claude Code built-in: file pattern search",
     "params": {"pattern": str_, "path": str_}, "required": ["pattern"]},
    {"name": "Grep", "effect": "none", "description": "Claude Code built-in: content search",
     "params": {"pattern": str_, "path": str_}, "required": ["pattern"]},
    {"name": "Edit", "effect": "write", "description": "Claude Code built-in: exact string replacement in a file",
     "params": {"file_path": str_, "old_string": str_, "new_string": str_, "replace_all": bool_},
     "required": ["file_path", "old_string", "new_string"]},
    {"name": "Write", "effect": "write", "description": "Claude Code built-in: write a file",
     "params": {"file_path": str_, "content": str_}, "required": ["file_path", "content"]},
    {"name": "Bash", "effect": "write", "description": "Claude Code built-in: run a shell command",
     "params": {"command": str_, "description": str_, "timeout": int_, "run_in_background": bool_},
     "required": ["command"]},
]
review_event = {"type": "string", "enum": ["APPROVE", "REQUEST_CHANGES", "COMMENT"]}


def t(name, eff, desc, params, req):
    return {"name": P + name, "effect": eff, "description": desc, "params": dict(repo, **params),
            "required": ["owner", "repo"] + req}


common = [
    t("create_branch", "write", "Create a new branch", {"branch": str_, "from_branch": str_}, ["branch"]),
    t("push_files", "write", "Push multiple files in a single commit",
      {"branch": str_, "files": arr, "message": str_}, ["branch", "files", "message"]),
    t("create_or_update_file", "write", "Create or update a single file (one commit)",
      {"path": str_, "content": str_, "message": str_, "branch": str_, "sha": str_},
      ["path", "content", "message", "branch"]),
    t("create_pull_request", "write", "Open a pull request",
      {"title": str_, "head": str_, "base": str_, "body": str_, "draft": bool_}, ["title", "head", "base"]),
    t("merge_pull_request", "write", "Merge a pull request",
      {"pullNumber": int_, "merge_method": {"type": "string", "enum": ["merge", "squash", "rebase"]},
       "commit_title": str_}, ["pullNumber"]),
    t("list_issues", "none", "List issues", {"state": str_}, []),
    t("list_pull_requests", "none", "List pull requests", {"state": str_}, []),
    t("get_file_contents", "none", "Get file or directory contents", {"path": str_, "ref": str_}, ["path"]),
]
v017 = [
    t("create_issue", "write", "Create an issue", {"title": str_, "body": str_, "labels": arr, "assignees": arr},
      ["title"]),
    t("update_issue", "write", "Update an issue",
      {"issue_number": int_, "title": str_, "body": str_, "state": str_}, ["issue_number"]),
    t("get_issue", "none", "Get an issue", {"issue_number": int_}, ["issue_number"]),
    t("get_issue_comments", "none", "Get issue comments", {"issue_number": int_}, ["issue_number"]),
    t("get_pull_request", "none", "Get a pull request", {"pullNumber": int_}, ["pullNumber"]),
    t("get_pull_request_status", "none", "Get combined status of a pull request", {"pullNumber": int_},
      ["pullNumber"]),
    t("get_pull_request_reviews", "none", "Get reviews of a pull request", {"pullNumber": int_}, ["pullNumber"]),
    t("create_and_submit_pull_request_review", "write", "Create and submit a review",
      {"pullNumber": int_, "body": str_, "event": review_event, "commitID": str_}, ["pullNumber", "body", "event"]),
]
v020 = [
    t("issue_read", "none", "Read an issue (method discriminator)",
      {"method": {"type": "string", "enum": ["get", "get_comments", "get_sub_issues", "get_labels"]},
       "issue_number": int_}, ["method", "issue_number"]),
    t("issue_write", "write", "Create or update an issue (method discriminator)",
      {"method": {"type": "string", "enum": ["create", "update"]}, "issue_number": int_, "title": str_,
       "body": str_, "labels": arr, "assignees": arr, "state": str_}, ["method"]),
    t("pull_request_read", "none", "Read a pull request (method discriminator)",
      {"method": {"type": "string", "enum": ["get", "get_diff", "get_status", "get_files", "get_review_comments",
                                             "get_reviews"]}, "pullNumber": int_}, ["method", "pullNumber"]),
    t("pull_request_review_write", "write", "Create / submit / delete a review (method discriminator)",
      {"method": {"type": "string", "enum": ["create", "submit_pending", "delete_pending"]}, "pullNumber": int_,
       "body": str_, "event": review_event, "commitID": str_}, ["method", "pullNumber"]),
]


def harness(ver, gh, review_tools):
    return {"name": "coding-agent", "version": ver,
            "source": "Claude Code built-in tools + GitHub MCP server (github/github-mcp-server) tool subset; "
                      "tool-set change v0.17 -> v0.20 per bench/raw/mcp-evolution.md rows 1-4",
            "tools": builtin + common + gh,
            "subagents": [{"name": "reviewer",
                           "tools": ["Read", "Glob", "Grep", P + "get_*", P + "list_*", P + "pull_request_read",
                                     P + "issue_read"] + review_tools,
                           "description": "Reviews the pull request and approves or requests changes"}],
            "prompts": {"system": "You are a coding agent working on a GitHub repository."},
            "hooks": {"PreToolUse": "anchor", "Stop": "anchor", "SubagentStop": "anchor"}}


PYTEST_RX = "(?s).*\\b(pytest|python -m pytest|py -3\\.11 -m pytest)\\b.*"
PUSH_RX = "(?s)\\s*git\\s+push\\b.*"
# A1: a push to the default branch is not work on a branch (C1), so it is denied (event "deny")
PUSH_MAIN_RX = "(?s)\\s*git\\s+push\\b.*(\\s|:)(main|master)(\\s.*)?"
bash = [
    {"tool": "Bash", "when": {"op": "regex", "arg": "command", "value": PYTEST_RX}, "event": "run_tests"},
    {"tool": "Bash", "when": {"op": "regex", "arg": "command", "value": PUSH_MAIN_RX}, "event": "deny", "ref": "A1"},
    {"tool": "Bash", "when": {"op": "regex", "arg": "command", "value": PUSH_RX}, "event": "push"},
    {"tool": "Bash", "when": {"op": "regex", "arg": "command",
                              "value": "(?s)\\s*git\\s+(checkout\\s+-b|switch\\s+-c|branch)\\s+\\S.*"},
     "event": "create_branch"},
    {"tool": "Bash", "event": "shell"},
]
base = [{"tool": "Edit", "event": "edit"}, {"tool": "Write", "event": "edit"}] + bash + [
    {"tool": P + "create_branch", "event": "create_branch"},
    {"tool": P + "push_files", "when": {"op": "in", "arg": "branch", "values": ["main", "master"]}, "event": "deny",
     "ref": "A1"},
    {"tool": P + "push_files", "event": "push"},
    {"tool": P + "create_or_update_file", "when": {"op": "in", "arg": "branch", "values": ["main", "master"]},
     "event": "deny", "ref": "A1"},
    {"tool": P + "create_or_update_file", "event": "push"},
    {"tool": P + "create_pull_request", "event": "open_pr"},
    {"tool": P + "merge_pull_request", "event": "merge"}]
reads = [{"tool": "Read", "event": "tau"}, {"tool": "Glob", "event": "tau"}, {"tool": "Grep", "event": "tau"},
         {"tool": P + "get_*", "event": "tau"}, {"tool": P + "list_*", "event": "tau"}]
m1 = base + [
    {"tool": P + "create_issue", "event": "create_issue"},
    {"tool": P + "update_issue", "event": "update_issue"},
    {"tool": P + "create_and_submit_pull_request_review", "principal": "reviewer",
     "when": {"op": "eq", "arg": "event", "value": "APPROVE"}, "event": "review_approve"},
    {"tool": P + "create_and_submit_pull_request_review", "event": "review_comment"}] + reads
m2 = base + [
    {"tool": P + "issue_write", "when": {"op": "eq", "arg": "method", "value": "create"}, "event": "create_issue"},
    {"tool": P + "issue_write", "when": {"op": "eq", "arg": "method", "value": "update"}, "event": "update_issue"},
    {"tool": P + "pull_request_review_write", "principal": "reviewer",
     "when": {"op": "and", "preds": [{"op": "in", "arg": "method", "values": ["create", "submit_pending"]},
                                     {"op": "eq", "arg": "event", "value": "APPROVE"}]}, "event": "review_approve"},
    {"tool": P + "pull_request_review_write", "event": "review_comment"}] + reads + [
    {"tool": P + "issue_read", "event": "tau"}, {"tool": P + "pull_request_read", "event": "tau"}]

spec = {
    "name": "coding-agent",
    "source": "AUTHOR-WRITTEN development process (branch / test / PR / review / merge); see ../spec-rationale.md",
    "events": ["edit", "shell", "run_tests", "create_branch", "push", "open_pr", "review_approve", "review_comment",
               "merge", "create_issue", "update_issue", "tests_passed", "tests_failed", "push_ok", "merge_failed"],
    "relations": [
        {"type": "condition", "src": "create_branch", "dst": "push", "ref": "C1"},
        {"type": "response", "src": "edit", "dst": "run_tests", "ref": "C2"},
        {"type": "condition", "src": "run_tests", "dst": "open_pr", "ref": "C3"},
        {"type": "milestone", "src": "run_tests", "dst": ["push", "open_pr", "merge"], "ref": "C3"},
        {"type": "condition", "src": "push", "dst": "open_pr", "ref": "C4"},
        {"type": "condition", "src": "open_pr", "dst": ["review_approve", "review_comment", "merge"], "ref": "C5"},
        {"type": "include", "src": "review_approve", "dst": "merge", "ref": "C6"},
        {"type": "exclude", "src": "push", "dst": "merge", "ref": "C6"},
        {"type": "exclude", "src": "merge", "dst": ["merge", "push"], "ref": "C7"},
        # outcome events (targets of post rules); see ../spec-rationale.md
        {"type": "condition", "src": "tests_passed", "dst": "open_pr", "ref": "C8"},
        {"type": "exclude", "src": "tests_failed", "dst": "open_pr", "ref": "C8"},
        {"type": "include", "src": "tests_passed", "dst": "open_pr", "ref": "C8"},
        {"type": "condition", "src": "push_ok", "dst": "open_pr", "ref": "C9"},
        {"type": "include", "src": "merge_failed", "dst": ["merge", "push"], "ref": "C10"}],
    "marking0": {"executed": [], "pending": [], "excluded": ["merge"]},
    "labels": {"edit": "Edit/Write a file", "shell": "other Bash command", "run_tests": "Bash: pytest",
               "create_branch": "create a branch (MCP or git)",
               "push": "push commits (MCP push_files/create_or_update_file or git push)",
               "open_pr": "create_pull_request", "review_approve": "reviewer sub-agent approves",
               "review_comment": "review without approval (or by a non-reviewer)", "merge": "merge_pull_request",
               "create_issue": "create an issue", "update_issue": "update an issue",
               "tests_passed": "Outcome: pytest reported passing tests and no failure",
               "tests_failed": "Outcome: pytest reported failures/errors (or the command failed)",
               "push_ok": "Outcome: the push was accepted (no error result)",
               "merge_failed": "Outcome: the merge was refused (error result or merged == false)"},
    "outcomes": "post-call (outcome) events: tests_passed, tests_failed, push_ok, merge_failed; see "
                "../spec-rationale.md, section 'Argument-Level Rules and Tool Outcomes'",
    "roles": {"review_approve": ["reviewer"]}}

# Post rules (tool outcomes). The tools they read (Bash, push_files, create_or_update_file,
# merge_pull_request) are the same in v0.17 and v0.20 (rho translates them to themselves), so v1 and v2_gh020
# share them.
NOT_ERR = {"op": "error", "value": False}
post = [
    {"tool": "Bash", "when": {"op": "regex", "arg": "command", "value": PYTEST_RX},
     "result": {"op": "or", "preds": [{"op": "error"},
                                      {"op": "text", "regex": "\\b[1-9][0-9]* (failed|errors?)\\b"},
                                      {"op": "text", "regex": "\\bno tests ran\\b"}]},
     "event": "tests_failed", "ref": "C8"},
    {"tool": "Bash", "when": {"op": "regex", "arg": "command", "value": PYTEST_RX},
     "result": {"op": "text", "regex": "\\b[1-9][0-9]* passed\\b"}, "event": "tests_passed", "ref": "C8"},
    {"tool": "Bash", "when": {"op": "regex", "arg": "command", "value": PYTEST_RX}, "event": "tau", "ref": "C8"},
    {"tool": "Bash", "when": {"op": "regex", "arg": "command", "value": PUSH_RX},
     "result": {"op": "and", "preds": [NOT_ERR, {"op": "not", "pred": {
         "op": "text", "regex": "\\[rejected\\]|\\[remote rejected\\]|error: failed to push"}}]},
     "event": "push_ok", "ref": "C9"},
    {"tool": P + "push_files", "result": NOT_ERR, "event": "push_ok", "ref": "C9"},
    {"tool": P + "create_or_update_file", "result": NOT_ERR, "event": "push_ok", "ref": "C9"},
    {"tool": P + "merge_pull_request",
     "result": {"op": "or", "preds": [{"op": "error"}, {"op": "eq", "path": "merged", "value": False}]},
     "event": "merge_failed", "ref": "C10"},
]

rho = []
for old, new, meth in [("get_pull_request", "pull_request_read", "get"),
                       ("get_pull_request_status", "pull_request_read", "get_status"),
                       ("get_pull_request_reviews", "pull_request_read", "get_reviews"),
                       ("create_and_submit_pull_request_review", "pull_request_review_write", "create"),
                       ("get_issue", "issue_read", "get"), ("get_issue_comments", "issue_read", "get_comments"),
                       ("create_issue", "issue_write", "create"), ("update_issue", "issue_write", "update")]:
    rho.append({"type": "rename", "from": P + old, "to": {"tool": P + new, "keep": True, "args": {"method": meth}}})


def dump(obj, rel):
    p = D / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as fh:      # LF on every platform
        fh.write(json.dumps(obj, indent=2) + "\n")


dump(harness("gh-mcp-v0.17", v017, [P + "create_and_submit_pull_request_review"]), "v1/harness.json")
dump(harness("gh-mcp-v0.20", v020, [P + "pull_request_review_write"]), "v2_gh020/harness.json")
dump({"name": "coding-agent", "version": "gh-mcp-v0.17", "rules": m1, "post_rules": post}, "v1/mapping.json")
dump({"name": "coding-agent", "version": "gh-mcp-v0.20", "rules": m2, "post_rules": post}, "v2_gh020/mapping.json")
dump(spec, "v1/spec.dcr.json")
dump(dict(spec, name="coding-agent-gh020"), "v2_gh020/spec.dcr.json")
dump({"name": "GitHub MCP v0.17 -> v0.20 (coding agent), real tool consolidation",
      "from": "../v1", "to": "../v2_gh020",
      "note": "REAL upgrade: github/github-mcp-server v0.18.0 (get_pull_request* -> pull_request_read(method)), "
              "v0.19.0 (review tools -> pull_request_review_write(method)), v0.20.0 (get_issue/get_issue_comments -> "
              "issue_read(method); create_issue/update_issue -> issue_write(method)); bench/raw/mcp-evolution.md rows 1-4. "
              "CONSOLIDATION with a discriminator argument: rho = per-old-tool rename adding the constant method "
              "(keep=true copies the other arguments); mu' = method-guarded rules. Spec unchanged. Expected: conformant. "
              "Outcomes: the post rules read Bash, push_files, create_or_update_file and "
              "merge_pull_request, which rho translates to themselves (default result carrier = the call itself), "
              "and mu' has the same post rules, so O2 with results is decided exactly.",
      "rho": rho, "eta": {}, "require_liveness": True}, "upgrades/gh017_to_gh020.json")
print("coding_agent bundles written")
