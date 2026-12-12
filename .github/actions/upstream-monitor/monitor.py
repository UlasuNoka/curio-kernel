#!/usr/bin/env python3
import glob
import html
import json
import os
import re
import subprocess
import tomllib
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET


def run(cmd, cwd=None, check=True):
    return subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=check)


def gh_api_json(endpoint):
    res = run(["gh", "api", endpoint], check=False)
    if res.returncode != 0 or not res.stdout.strip():
        return None
    try:
        return json.loads(res.stdout)
    except json.JSONDecodeError:
        return None


def ls_remote_heads(url):
    res = run(["git", "ls-remote", "--heads", url], check=False)
    if res.returncode != 0:
        return {}
    heads = {}
    for line in res.stdout.splitlines():
        parts = line.split("\t", 1)
        if len(parts) == 2 and parts[1].startswith("refs/heads/"):
            heads[parts[1][len("refs/heads/"):]] = parts[0]
    return heads


def ls_remote_head_sha(url):
    res = run(["git", "ls-remote", url, "HEAD"], check=False)
    if res.returncode != 0 or not res.stdout.strip():
        return ""
    return res.stdout.strip().split()[0]


def fetch_text(url, limit=None):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "curio-kernel-monitor"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read(limit) if limit else resp.read()
        return raw.decode("utf-8", errors="replace")
    except Exception:
        return ""


def fetch_github_makefile_version(owner_repo, ref):
    head = fetch_text(f"https://raw.githubusercontent.com/{owner_repo}/{ref}/Makefile", 2048)
    if not head:
        return "unknown"
    ver = re.search(r"^VERSION\s*=\s*(\d+)", head, re.M)
    pl = re.search(r"^PATCHLEVEL\s*=\s*(\d+)", head, re.M)
    sl = re.search(r"^SUBLEVEL\s*=\s*(\d+)", head, re.M)
    if ver and pl and sl:
        return f"{ver.group(1)}.{pl.group(1)}.{sl.group(1)}"
    return "unknown"


def fetch_github_commit_info(owner_repo, ref):
    data = gh_api_json(f"repos/{owner_repo}/commits/{ref}")
    if not data:
        return "unknown", ""
    commit = data.get("commit") or {}
    cdate = ((commit.get("committer") or {}).get("date") or "")[:10] or "unknown"
    subj = (commit.get("message") or "").splitlines()[0].strip()
    return cdate, subj


def fetch_github_compare(owner_repo, base_sha, head_sha):
    data = gh_api_json(f"repos/{owner_repo}/compare/{base_sha}...{head_sha}")
    if not data:
        return None
    commits = []
    for c in data.get("commits") or []:
        c_meta = c.get("commit") or {}
        cdate = ((c_meta.get("committer") or {}).get("date") or "")[:10]
        author = ((c_meta.get("author") or {}).get("name") or "unknown")
        msg = (c_meta.get("message") or "").splitlines()[0].strip()
        commits.append((c.get("sha", "")[:8], cdate, author, msg))
    files = []
    for f in data.get("files") or []:
        files.append((
            f.get("status", "modified"),
            f.get("filename", ""),
            f.get("additions", 0),
            f.get("deletions", 0),
        ))
    return {
        "ahead_by": data.get("ahead_by", len(commits)),
        "commits": commits,
        "files": files,
        "url": data.get("html_url", f"https://github.com/{owner_repo}/compare/{base_sha}...{head_sha}"),
    }


def parse_version_tuple(text):
    m = re.search(r"(?:^|[_\-/])(\d+)\.(\d+)(?:\.(\d+))?(?:[_\-/]|$)", text)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or "0"))


def android_os_letter(os_major):
    if os_major == 14:
        return "u"
    if os_major == 15:
        return "v"
    if os_major >= 16:
        return chr(ord("b") + (os_major - 16))
    return ""


def xml_os_level(xml_name, stems):
    low = xml_name.lower()
    suffix = low
    for st in stems:
        suffix = suffix.replace(st.lower(), "")
    m_num = re.search(r"(?:^|[_-])a?(\d{2})(?:\.(\d+))?(?:[_.-]|$)", suffix)
    if m_num:
        return int(m_num.group(1))
    m_let = re.search(r"(?:^|_)([uvbcdefgh])(?:_|\.xml)", suffix)
    if m_let:
        ch = m_let.group(1)
        if ch == "u":
            return 14
        if ch == "v":
            return 15
        return 16 + (ord(ch) - ord("b"))
    return 0


def token_matches(text, stems):
    low = text.lower()
    return any(re.search(rf"(?:^|_){re.escape(st.lower())}(?:_|\.xml$|$)", low) for st in stems if st)


def derive_device_stems(manifest_name, common_rev):
    stems = []
    m_stem = os.path.splitext(os.path.basename(manifest_name))[0]
    if m_stem and not re.match(r"^a\d+$", m_stem, re.I):
        stems.append(m_stem)
    if common_rev:
        tail = common_rev.split("/")[-1]
        m_br = re.search(r"\d+\.\d+\.\d+_([a-z0-9_]+)$", tail, re.I)
        if m_br and m_br.group(1) not in stems:
            stems.append(m_br.group(1))
    return stems


def parse_manifest_projects(xml_text):
    root = ET.fromstring(xml_text)
    remotes = {r.get("name"): r.get("fetch", "").rstrip("/") for r in root.findall("remote")}
    default = root.find("default")
    def_rem = default.get("remote") if default is not None else None
    def_rev = default.get("revision") if default is not None else None
    projects = {}
    for proj in root.findall("project"):
        name = proj.get("name", "")
        rel_path = proj.get("path", name)
        rem_name = proj.get("remote", def_rem)
        rev = proj.get("revision", def_rev) or ""
        projects[name] = {
            "path": rel_path,
            "remote": rem_name,
            "base_url": remotes.get(rem_name, ""),
            "revision": rev,
        }
    return projects


def check_kernel_targets(root):
    kernel_rows = []
    manifest_rows = []
    manifest_diffs = []
    alerts = []
    seen_manifest_queries = set()

    for cp in sorted(glob.glob(os.path.join(root, "targets/**/profiles/*.toml"), recursive=True)):
        norm = os.path.relpath(cp, root).replace("\\", "/")
        target_dir = os.path.dirname(os.path.dirname(norm))
        with open(cp, "rb") as tf:
            raw_toml = tomllib.load(tf)
        dev = raw_toml.get("device") or {}
        src = raw_toml.get("source") or {}
        krn = raw_toml.get("kernel") or {}

        model = str(dev.get("id", ""))
        os_ver = str(dev.get("os", ""))
        os_major = int(re.sub(r"[^0-9]", "", os_ver) or "0")
        os_letter = android_os_letter(os_major)
        manifest_name = str(src.get("manifest", ""))
        platform_cfg = str(dev.get("platform", ""))
        platform = platform_cfg.split("/")[-1]
        localver = str(krn.get("localversion", ""))
        m_pin_ver = re.match(r"^(\d+\.\d+\.\d+)", localver)
        pinned_kver = m_pin_ver.group(1) if m_pin_ver else ""

        manifest_path = os.path.join(root, target_dir, "manifests", manifest_name)
        if not os.path.isfile(manifest_path):
            continue

        local_xml_txt = open(manifest_path, "r", encoding="utf-8").read()
        local_projects = parse_manifest_projects(local_xml_txt)

        common_rev = ""
        for pinfo in local_projects.values():
            if pinfo["path"] == "common" or pinfo["path"].endswith("/common"):
                common_rev = pinfo["revision"]
                break
        stems = derive_device_stems(manifest_name, common_rev)

        for proj_name, pinfo in local_projects.items():
            base_url = pinfo["base_url"]
            rev = pinfo["revision"]
            p_path = pinfo["path"]
            gh_match = re.match(r"^https://github\.com/([^/]+)/([^/]+)$", f"{base_url}/{proj_name}")
            if not gh_match:
                continue

            gh_org = gh_match.group(1)
            gh_repo = f"{gh_org}/{gh_match.group(2)}"
            repo_url = f"{base_url}/{proj_name}.git"
            heads = ls_remote_heads(repo_url)
            head_sha = heads.get(rev, "")
            is_common = p_path == "common" or p_path.endswith("/common")

            kver = fetch_github_makefile_version(gh_repo, head_sha or rev) if is_common else "n/a"
            cdate, last_subj = fetch_github_commit_info(gh_repo, head_sha or rev)

            if is_common and pinned_kver and kver not in ("unknown", "n/a") and kver != pinned_kver:
                alerts.append(f"Kernel sublevel updated on `{gh_repo}` (`{rev}`): `{pinned_kver}` -> `{kver}` ({cdate})")

            newer_branches = []
            cur_ver = parse_version_tuple(rev) or (os_major, 0, 0)
            for bname in sorted(heads):
                if stems and not token_matches(bname, stems):
                    continue
                if bname == rev:
                    continue
                bver = parse_version_tuple(bname)
                if bver and bver > cur_ver:
                    newer_branches.append(bname)
                elif os_letter and f"_{chr(ord(os_letter) + 1)}_" in bname.lower():
                    newer_branches.append(bname)

            if newer_branches:
                alerts.append(f"New kernel branch(es) on `{gh_repo}` for `{model}` ({os_ver}): " + ", ".join(f"`{b}`" for b in newer_branches))

            role = "common" if is_common else "vendor-dt"
            kernel_rows.append((
                f"{model} ({os_ver})",
                role,
                gh_repo,
                rev,
                head_sha[:12] if head_sha else "unmatched",
                kver,
                cdate,
                last_subj[:64] if last_subj else "",
                ", ".join(newer_branches) if newer_branches else "none",
            ))

            brand_prefix = rev.split("/", 1)[0] if "/" in rev else (platform_cfg.split("/", 1)[0] if "/" in platform_cfg else "")
            if is_common and brand_prefix and platform:
                km_branch = f"{brand_prefix}/{platform}"
                qkey = (gh_org, km_branch, tuple(stems))
                if qkey not in seen_manifest_queries:
                    seen_manifest_queries.add(qkey)
                    km_heads = ls_remote_heads(f"https://github.com/{gh_org}/kernel_manifest.git")
                    newer_km_branches = [
                        b for b in sorted(km_heads)
                        if b.startswith(km_branch) and b != km_branch
                    ]
                    contents = gh_api_json(f"repos/{gh_org}/kernel_manifest/contents?ref={km_branch}")
                    if isinstance(contents, list):
                        xml_files = sorted(item["name"] for item in contents if item.get("name", "").endswith(".xml"))
                        matched_xmls = [x for x in xml_files if token_matches(x, stems)] if stems else xml_files
                        higher_xmls = [x for x in matched_xmls if xml_os_level(x, stems) > os_major]
                        if higher_xmls:
                            alerts.append(f"New OS XML manifest(s) in `{gh_org}/kernel_manifest` ({km_branch}): " + ", ".join(f"`{x}`" for x in higher_xmls))
                        if newer_km_branches:
                            alerts.append(f"New manifest branch(es) in `{gh_org}/kernel_manifest`: " + ", ".join(f"`{b}`" for b in newer_km_branches))

                        primary_stem = stems[0] if stems else ""
                        cur_xml = f"{primary_stem}_{os_letter}.xml" if primary_stem and os_letter else ""
                        if cur_xml not in matched_xmls:
                            same_os = [x for x in matched_xmls if xml_os_level(x, stems) == os_major]
                            cur_xml = same_os[0] if same_os else ""
                        if cur_xml:
                            up_txt = fetch_text(f"https://raw.githubusercontent.com/{gh_org}/kernel_manifest/{km_branch}/{cur_xml}")
                            if up_txt:
                                up_projs = parse_manifest_projects(up_txt)
                                diffs = []
                                for pname, loc_info in sorted(local_projects.items()):
                                    if pname not in up_projs:
                                        diffs.append((pname, loc_info["revision"], "<removed>"))
                                    elif loc_info["revision"] != up_projs[pname]["revision"]:
                                        diffs.append((pname, loc_info["revision"], up_projs[pname]["revision"]))
                                if diffs:
                                    manifest_diffs.append((f"{gh_org}/kernel_manifest ({km_branch}/{cur_xml})", diffs))
                                    alerts.append(f"Upstream XML `{cur_xml}` updated {len(diffs)} tracked project(s) vs `{manifest_name}`")

                        manifest_rows.append((
                            f"{gh_org}/kernel_manifest",
                            km_branch,
                            ", ".join(matched_xmls) if matched_xmls else f"{len(xml_files)} XMLs",
                            ", ".join(higher_xmls + newer_km_branches) if (higher_xmls or newer_km_branches) else "none",
                        ))

    return kernel_rows, manifest_rows, manifest_diffs, alerts


def check_pinned_deps(root):
    conf_path = os.path.join(root, ".github/actions/kernel-pipeline/config/defaults.conf")
    txt = open(conf_path, "r", encoding="utf-8").read()
    kv = {m.group(1): m.group(2) for m in re.finditer(r'^([A-Z0-9_]+)="([^"]*)"', txt, re.M)}

    dep_rows = []
    dep_changelogs = []
    alerts = []
    deps = [
        ("Baseband-guard", "BBG_REPO_URL", "BBG_REPO_REF"),
        ("AnyKernel3", "AK3_REPO_URL", "AK3_REPO_REF"),
        ("gki-verifier", "GKI_VERIFIER_REPO_URL", "GKI_VERIFIER_REPO_REF"),
    ]
    for label, url_k, ref_k in deps:
        url = kv.get(url_k, "")
        pinned = kv.get(ref_k, "")
        if not url or not pinned:
            continue
        live = ls_remote_head_sha(url)
        if not live:
            status = "UNREACHABLE"
        elif live == pinned:
            status = "UP_TO_DATE"
        else:
            gh_m = re.match(r"^https://github\.com/([^/]+/[^/.]+?)(?:\.git)?$", url)
            cmp_info = fetch_github_compare(gh_m.group(1), pinned, live) if gh_m else None
            ahead = cmp_info["ahead_by"] if cmp_info else None
            status = f"UPDATE_AVAILABLE (+{ahead} commits)" if ahead is not None else "UPDATE_AVAILABLE"
            alerts.append(f"`{label}` has upstream updates: `{pinned[:12]}` -> `{live[:12]}`" + (f" (+{ahead} commits)" if ahead else ""))
            if cmp_info:
                dep_changelogs.append((label, pinned[:12], live[:12], cmp_info))
        dep_rows.append((label, pinned[:12], live[:12] if live else "error", status))

    return dep_rows, dep_changelogs, alerts


def check_ci_tools(root):
    tool_rows = []
    tool_releases = []
    alerts = []

    tools = []
    setup_txt = open(os.path.join(root, ".github/actions/runner-setup/setup.sh"), "r", encoding="utf-8").read()
    m_cc = re.search(r"ccache/releases/download/(v[0-9.]+)/", setup_txt)
    if m_cc:
        tools.append(("ccache", "ccache/ccache", m_cc.group(1)))

    lint_path = os.path.join(root, ".github/workflows/lint.yml")
    if os.path.isfile(lint_path):
        lint_txt = open(lint_path, "r", encoding="utf-8").read()
        m_al = re.search(r"actionlint/releases/download/(v[0-9.]+)/", lint_txt)
        if m_al:
            tools.append(("actionlint", "rhysd/actionlint", m_al.group(1)))

    for name, gh_repo, pinned_ver in tools:
        res = run(["gh", "release", "view", "--repo", gh_repo, "--json", "tagName,publishedAt,body,url"], check=False)
        if res.returncode != 0 or not res.stdout.strip():
            tool_rows.append((name, pinned_ver, "error", "UNREACHABLE"))
            continue
        rel = json.loads(res.stdout)
        latest = rel.get("tagName", "error")
        st = "UP_TO_DATE" if latest == pinned_ver else "UPDATE_AVAILABLE"
        if st == "UPDATE_AVAILABLE":
            pub = (rel.get("publishedAt") or "")[:10]
            alerts.append(f"`{name}` release update: `{pinned_ver}` -> `{latest}` ({pub})")
            tool_releases.append((name, pinned_ver, latest, pub, rel.get("url", ""), rel.get("body", "")))
        tool_rows.append((name, pinned_ver, latest, st))

    return tool_rows, tool_releases, alerts


def render_markdown(kernel_rows, manifest_rows, manifest_diffs, dep_rows, dep_changelogs, tool_rows, tool_releases, alerts):
    lines = ["### Curio Kernel Upstream Monitor", ""]
    if alerts:
        lines.append("#### Actionable Updates Detected")
        lines.append("")
        for a in alerts:
            lines.append(f"- {a}")
        lines.append("")
    else:
        lines.append("Status: no new OS branches, manifests, or dependency updates detected.")
        lines.append("")

    lines.append("#### Tracked Kernel Sources")
    lines.append("")
    lines.append("| Target | Role | Repository | Tracked Branch | HEAD | Version | Date | Latest Commit | Newer Branches |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for r in kernel_rows:
        lines.append(f"| `{r[0]}` | `{r[1]}` | `{r[2]}` | `{r[3]}` | `{r[4]}` | `{r[5]}` | `{r[6]}` | `{r[7]}` | `{r[8]}` |")

    if manifest_rows:
        lines.append("")
        lines.append("#### OEM Manifest Repositories")
        lines.append("")
        lines.append("| Repository | Branch | Matching XMLs | Newer OS XMLs / Branches |")
        lines.append("|---|---|---|---|")
        for r in manifest_rows:
            lines.append(f"| `{r[0]}` | `{r[1]}` | `{r[2]}` | `{r[3]}` |")

    if manifest_diffs:
        lines.append("")
        lines.append("#### Manifest Revision Diffs (Tracked Projects)")
        for title, diffs in manifest_diffs:
            lines.append("")
            lines.append(f"<details><summary>{title} ({len(diffs)} tracked project change(s))</summary>")
            lines.append("")
            lines.append("| Project | Local Revision | Upstream Revision |")
            lines.append("|---|---|---|")
            for pname, lrev, urev in diffs:
                lines.append(f"| `{pname}` | `{lrev}` | `{urev}` |")
            lines.append("")
            lines.append("</details>")

    lines.append("")
    lines.append("#### Pinned Dependencies & CI Tools")
    lines.append("")
    lines.append("| Component | Pinned | Upstream | Status |")
    lines.append("|---|---|---|---|")
    for r in dep_rows + tool_rows:
        lines.append(f"| `{r[0]}` | `{r[1]}` | `{r[2]}` | `{r[3]}` |")

    if dep_changelogs:
        lines.append("")
        lines.append("#### Dependency Changelogs")
        for label, old_s, new_s, cmp_info in dep_changelogs:
            lines.append("")
            lines.append(f"<details><summary>{label}: {old_s}..{new_s} (+{cmp_info['ahead_by']} commits)</summary>")
            lines.append("")
            lines.append(f"Compare: {cmp_info['url']}")
            lines.append("")
            for sha, cdate, author, msg in cmp_info["commits"][-25:]:
                safe_msg = msg.replace("`", "'")
                lines.append(f"- `{sha}` ({cdate}, {author}): {safe_msg}")
            if cmp_info["files"]:
                lines.append("")
                lines.append("Changed files:")
                for st, fn, add_n, del_n in cmp_info["files"][:30]:
                    lines.append(f"- `{st}` `{fn}` (`+{add_n}/-{del_n}`)")
            lines.append("")
            lines.append("</details>")

    if tool_releases:
        lines.append("")
        lines.append("#### CI Tool Release Notes")
        for name, old_v, new_v, pub, url, body in tool_releases:
            lines.append("")
            lines.append(f"<details><summary>{name}: {old_v} -> {new_v} ({pub})</summary>")
            lines.append("")
            if url:
                lines.append(f"Release: {url}")
                lines.append("")
            clean_body = "\n".join(body.encode("ascii", "ignore").decode("ascii").splitlines()[:30]).strip()
            if clean_body:
                lines.append(clean_body)
            lines.append("")
            lines.append("</details>")

    return "\n".join(lines) + "\n"


def format_alert_html(alert_text):
    esc = html.escape(alert_text, quote=False)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", esc)


def render_telegram_html(repo, kernel_rows, manifest_diffs, dep_changelogs, tool_releases, alerts):
    branch = os.environ.get("GITHUB_REF_NAME", "").strip()
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()

    parts = ["<b>Curio Kernel Upstream Monitor</b>"]
    if repo:
        br_txt = f" ({html.escape(branch)})" if branch else ""
        parts.append(f"Repo: <code>{html.escape(repo)}</code>{br_txt}")

    parts.append("")
    if alerts:
        parts.append(f"<b>Updates detected ({len(alerts)}):</b>")
        for a in alerts[:15]:
            parts.append(f"- {format_alert_html(a)}")
    else:
        parts.append("Status: <b>All tracked sources are up to date</b>")

    parts.append("")
    parts.append("<b>Kernel Sources:</b>")
    for r in kernel_rows:
        target, role, _gh_repo, _rev, head_s, kver, cdate, _subj, newer = r
        ver_info = kver if kver not in ("n/a", "unknown") else head_s
        newer_txt = f" | newer: <code>{html.escape(newer)}</code>" if newer != "none" else ""
        parts.append(f"- <code>{html.escape(target)}</code> [{html.escape(role)}]: <code>{html.escape(ver_info)}</code> ({html.escape(cdate)}){newer_txt}")

    detail_blocks = []
    for label, old_s, new_s, cmp_info in dep_changelogs:
        b_lines = [f"<b>{html.escape(label)}</b>: <code>{html.escape(old_s)}..{html.escape(new_s)}</code> (+{cmp_info['ahead_by']} commits)"]
        for sha, cdate, author, msg in cmp_info["commits"][-10:]:
            safe_author = html.escape(author.encode("ascii", "ignore").decode("ascii") or author)
            safe_msg = html.escape(msg.encode("ascii", "ignore").decode("ascii") or msg)
            b_lines.append(f"- <code>{html.escape(sha)}</code> ({html.escape(cdate)}, {safe_author}): {safe_msg}")
        if cmp_info["files"]:
            file_items = [f"{html.escape(fn)} (+{a}/-{d})" for _st, fn, a, d in cmp_info["files"][:8]]
            b_lines.append("Files: " + ", ".join(file_items))
        detail_blocks.append("<blockquote expandable>" + "\n".join(b_lines) + "</blockquote>")

    for title, diffs in manifest_diffs:
        b_lines = [f"<b>Manifest Diff</b>: {html.escape(title)}"]
        for pname, lrev, urev in diffs[:10]:
            b_lines.append(f"- <code>{html.escape(pname)}</code>: <code>{html.escape(lrev[:16])}</code> -> <code>{html.escape(urev[:16])}</code>")
        detail_blocks.append("<blockquote expandable>" + "\n".join(b_lines) + "</blockquote>")

    for name, old_v, new_v, pub, url, _body in tool_releases:
        link = f' | <a href="{html.escape(url, quote=True)}">Release Notes</a>' if url else ""
        detail_blocks.append(
            f"<blockquote expandable><b>{html.escape(name)}</b>: <code>{html.escape(old_v)}</code> -> <code>{html.escape(new_v)}</code> ({html.escape(pub)}){link}</blockquote>"
        )

    footer = ""
    if repo and run_id:
        run_url = f"{server}/{repo}/actions/runs/{run_id}"
        footer = f'\n\n<a href="{html.escape(run_url, quote=True)}">Open Workflow Run Summary</a>'

    head_text = "\n".join(parts)
    for blk in detail_blocks:
        candidate = head_text + "\n\n" + blk
        if len(candidate) + len(footer) <= 3950:
            head_text = candidate

    return head_text + footer


def send_telegram_notification(token, chat_id, message_html):
    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({
        "chat_id": chat_id,
        "text": message_html,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    req = urllib.request.Request(api_url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
        if body.get("ok"):
            print("[OK] Sent Telegram notification.")
            return True
        print(f"[WARN] Telegram API returned ok=false: {body.get('description', 'unknown error')}")
    except urllib.error.HTTPError as exc:
        err_txt = exc.read().decode("utf-8", errors="replace")[:200]
        print(f"[WARN] Telegram HTTP {exc.code}: {err_txt}")
    except Exception as exc:
        print(f"[WARN] Telegram notification failed: {type(exc).__name__}")
    return False


def main():
    root = os.getcwd()
    repo = os.environ.get("TARGET_REPO", "").strip()
    if os.environ.get("EVENT_NAME") == "workflow_dispatch":
        notify_always = os.environ.get("INPUT_NOTIFY_ALWAYS", "false").lower() == "true"
    else:
        notify_always = False

    kernel_rows, manifest_rows, manifest_diffs, k_alerts = check_kernel_targets(root)
    dep_rows, dep_changelogs, d_alerts = check_pinned_deps(root)
    tool_rows, tool_releases, t_alerts = check_ci_tools(root)
    alerts = k_alerts + d_alerts + t_alerts

    md = render_markdown(kernel_rows, manifest_rows, manifest_diffs, dep_rows, dep_changelogs, tool_rows, tool_releases, alerts)
    print(md)

    gh_sum = os.environ.get("GITHUB_STEP_SUMMARY")
    if gh_sum:
        with open(gh_sum, "a", encoding="utf-8") as f:
            f.write(md)

    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not tg_token or not tg_chat:
        print("[INFO] Telegram secrets not configured; skipping notification.")
    elif alerts or notify_always:
        tg_msg = render_telegram_html(repo, kernel_rows, manifest_diffs, dep_changelogs, tool_releases, alerts)
        send_telegram_notification(tg_token, tg_chat, tg_msg)
    else:
        print("[OK] Everything is up to date; skipping Telegram notification.")


if __name__ == "__main__":
    main()
