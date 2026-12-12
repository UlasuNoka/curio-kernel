#!/usr/bin/env python3
import glob
import html
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request


def collect_artifact_links(repo, run_id, wanted_names):
    if not repo or not run_id or not wanted_names:
        return {}
    res = subprocess.run(
        ["gh", "api", f"repos/{repo}/actions/runs/{run_id}/artifacts"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return {}
    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError:
        return {}

    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    links = {}
    for art in data.get("artifacts") or []:
        name = art.get("name", "")
        art_id = art.get("id")
        if name in wanted_names and art_id:
            links[name] = (
                f"{server}/{repo}/actions/runs/{run_id}/artifacts/{art_id}",
                art.get("size_in_bytes", 0),
            )
    return links


def active_subsystems():
    flag_map = [
        ("CFG_HMBIRD", "hmbird"),
        ("CFG_OPT", "opt"),
        ("CFG_WAKELOCK_BLOCKER", "wakelock-blocker"),
        ("CFG_REKERNEL", "rekernel"),
        ("CFG_USB_SDP_900MA", "usb-sdp-900ma"),
        ("CFG_BBG", "bbg"),
        ("CFG_BBR", "bbr"),
        ("CFG_BBR3", "bbr3"),
        ("CFG_TTL", "ttl"),
        ("CFG_IP_SET", "ipset"),
        ("CFG_UNICODE", "unicode"),
        ("CFG_NTSYNC", "ntsync"),
        ("CFG_CONTAINERS", "containers"),
        ("CFG_USB_GADGET", "usb-gadget"),
    ]
    return " ".join(lbl for key, lbl in flag_map if os.environ.get(key) == "true") or "none"


def render_build_html():
    repo = os.environ.get("TARGET_REPO", "").strip()
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    branch = os.environ.get("GITHUB_REF_NAME", "").strip()

    compile_out = os.environ.get("STEP_COMPILE_OUTCOME", "")
    package_out = os.environ.get("STEP_PACKAGE_OUTCOME", "")
    report_out = os.environ.get("STEP_REPORT_OUTCOME", "")
    is_success = compile_out == "success" and package_out == "success" and report_out == "success"

    model = os.environ.get("CFG_MODEL", "unknown")
    os_ver = os.environ.get("CFG_OS_VERSION", "unknown")
    kfull = os.environ.get("KERNEL_FULL_VER", "unknown")
    opt_lvl = os.environ.get("CFG_OPTIMIZE_LEVEL", "O2")
    lto = os.environ.get("CFG_LTO", "none")
    btime = os.environ.get("BUILD_TIME", "0")
    warns = os.environ.get("WARNINGS_COUNT", "0")
    clean = os.environ.get("INPUT_CLEAN", "false") == "true"

    status_label = "SUCCESS" if is_success else "FAILED"
    lines = [
        f"<b>Curio Kernel Build: {html.escape(status_label)}</b>",
        f"Target: <code>{html.escape(model)}</code> (<code>{html.escape(os_ver)}</code>) | <code>{html.escape(kfull)}</code>",
    ]
    if repo:
        br_txt = f" ({html.escape(branch)})" if branch else ""
        lines.append(f"Repo: <code>{html.escape(repo)}</code>{br_txt}")

    if not is_success:
        failed_stages = []
        if compile_out == "failure":
            failed_stages.append("compile")
        if package_out == "failure":
            failed_stages.append("package-verify")
        if report_out == "failure":
            failed_stages.append("report")
        if not failed_stages:
            failed_stages.append("pre-compile / setup")
        lines.append(f"Failed stage: <code>{html.escape(', '.join(failed_stages))}</code>")

    if os.environ.get("KMI_VERDICT"):
        k_v = os.environ.get("KMI_VERDICT", "")
        k_m = os.environ.get("KMI_CRC_MISMATCHES", "0")
        k_ms = os.environ.get("KMI_MISSING_SYMBOLS", "0")
        k_ad = os.environ.get("KMI_ADDED_SYMBOLS", "0")
        lines.append(f"KMI Audit: <code>{html.escape(k_v)}</code> (mismatches={k_m}, missing={k_ms}, added=+{k_ad})")

    if is_success:
        lines.append("")
        lines.append(
            f"Profile: <code>opt={html.escape(opt_lvl)}</code> <code>lto={html.escape(lto)}</code> | "
            f"time=<code>{html.escape(btime)}s</code> | warnings=<code>{html.escape(warns)}</code>"
        )
        if not clean:
            hit = os.environ.get("CCACHE_HIT_RATE", "0.0%")
            direct = os.environ.get("CCACHE_DIRECT_RATE", "0.0%")
            lines.append(f"ccache: hit=<code>{html.escape(hit)}</code> direct=<code>{html.escape(direct)}</code>")
        lines.append(f"Subsystems: <code>{html.escape(active_subsystems())}</code>")

        zip_name = os.environ.get("ZIP_NAME", "")
        boot_name = os.environ.get("BOOT_IMG_NAME", "")
        dbg_name = os.environ.get("DEBUG_ZIP_NAME", "") if os.environ.get("INPUT_DEBUG") == "true" else ""
        wanted = {n for n in (zip_name, boot_name, dbg_name) if n}
        art_links = collect_artifact_links(repo, run_id, wanted)

        if wanted:
            lines.append("")
            lines.append("<b>Artifacts:</b>")
            for aname in (zip_name, boot_name, dbg_name):
                if not aname:
                    continue
                if aname in art_links:
                    url, sz = art_links[aname]
                    sz_mb = sz / (1024 * 1024)
                    lines.append(f'- <a href="{html.escape(url, quote=True)}">{html.escape(aname)}</a> ({sz_mb:.1f} MiB)')
                else:
                    lines.append(f"- <code>{html.escape(aname)}</code>")

        sha_lines = []
        if os.environ.get("IMG_SHA256"):
            sha_lines.append(f"Image: <code>{html.escape(os.environ['IMG_SHA256'])}</code>")
        if os.environ.get("ZIP_SHA256"):
            sha_lines.append(f"ZIP: <code>{html.escape(os.environ['ZIP_SHA256'])}</code>")
        if os.environ.get("BOOT_IMG_SHA256"):
            sha_lines.append(f"Boot: <code>{html.escape(os.environ['BOOT_IMG_SHA256'])}</code>")
        if sha_lines:
            lines.append("")
            lines.append("<blockquote expandable><b>SHA256 Checksums</b>\n" + "\n".join(sha_lines) + "</blockquote>")

    if repo and run_id:
        run_url = f"{server}/{repo}/actions/runs/{run_id}"
        lines.append("")
        lines.append(f'<a href="{html.escape(run_url, quote=True)}">Open Workflow Run Summary</a>')

    msg = "\n".join(lines)
    if len(msg) > 4000:
        msg = msg[:3950] + "..."
    return msg


def render_release_html():
    tag = os.environ.get("RELEASE_TAG", "")
    rel_url = os.environ.get("RELEASE_URL", "")
    run_url = os.environ.get("RUN_URL", "")
    files = sorted(glob.glob("./release-artifacts/*.zip") + glob.glob("./release-artifacts/*.img"))

    lines = [
        "<b>Curio Kernel Draft Release Ready</b>",
        f"Tag: <code>{html.escape(tag)}</code>",
        "",
        f"<b>Assets ({len(files)}):</b>",
    ]
    for fp in files:
        sz = os.path.getsize(fp) / (1024 * 1024)
        lines.append(f"- <code>{html.escape(os.path.basename(fp))}</code> ({sz:.1f} MiB)")

    links = []
    if rel_url:
        links.append(f'<a href="{html.escape(rel_url, quote=True)}">Open Draft Release</a>')
    if run_url:
        links.append(f'<a href="{html.escape(run_url, quote=True)}">Workflow Run</a>')
    if links:
        lines.append("")
        lines.append(" | ".join(links))

    msg = "\n".join(lines)
    if len(msg) > 4000:
        msg = msg[:3950] + "..."
    return msg


def send_telegram(token, chat_id, message_html):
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
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("[INFO] Telegram secrets not configured; skipping notification.")
        return

    if "--release" in sys.argv[1:]:
        msg = render_release_html()
    else:
        msg = render_build_html()
    send_telegram(token, chat_id, msg)


if __name__ == "__main__":
    main()
