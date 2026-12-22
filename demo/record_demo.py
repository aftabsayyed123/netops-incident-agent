"""Records the NetOps demo video: a P1 fiber cut is detected and correlated, the GPT agent investigates with
read-only tools, code validates it, the approval appears in Slack, it is approved there, the fix runs, a Jira ticket
is opened and the postmortem is written.

Before running:  the agent runs with your .env (uvicorn netops.api:app --port 8020), the cloudflared tunnel is up and
                 the Slack app's Request URL points at it (see README), Slack + Jira are set in .env.
One-time setup:  pip install playwright imageio-ffmpeg       (uses your installed Google Chrome)
                 python demo/record_demo.py --setup          → sign in to Slack and Jira once in the window that opens
Run:             python demo/record_demo.py --pace 1.3       → demo/output/netops_demo.mp4 + demo/output/timeline.txt

Each run creates one real incident: a real GPT investigation (~$0.01), one Slack approval and one Jira ticket.
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

W, H = 1600, 900
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "demo" / "output"
PROFILE = ROOT / "demo" / ".chrome-profile"
API = "http://127.0.0.1:8020"
SCENARIO = "fiber_cut_agg2"

OVERLAY = """
(() => {
  if (window.top !== window || window.__demo) return;
  window.__demo = true;
  const CSS = `
    #demo-cursor{position:fixed;width:22px;height:22px;border-radius:50%;background:rgba(43,89,195,.35);
      border:2px solid #2b59c3;pointer-events:none;z-index:2147483647;transform:translate(-50%,-50%);left:50%;top:50%}
    #demo-cursor.down{transform:translate(-50%,-50%) scale(.7)}
    #demo-caption{position:fixed;left:50%;bottom:28px;transform:translateX(-50%);max-width:78%;padding:12px 22px;
      border-radius:12px;background:rgba(17,24,39,.88);color:#fff;font:600 22px/1.35 system-ui,sans-serif;
      text-align:center;z-index:2147483646;pointer-events:none;opacity:0;transition:opacity .3s}
    .demo-ring{position:fixed;border:3px solid #f79009;border-radius:10px;box-shadow:0 0 0 6px rgba(247,144,9,.25);
      pointer-events:none;z-index:2147483645;transition:opacity .3s}
    #demo-card{position:fixed;inset:0;background:#111827;color:#fff;display:flex;flex-direction:column;
      align-items:center;justify-content:center;gap:18px;z-index:2147483647;font-family:system-ui,sans-serif;text-align:center}
    #demo-card h1{font-size:54px;margin:0;padding:0 40px} #demo-card p{font-size:26px;line-height:1.6;margin:0;color:#c7d2fe;white-space:pre-line}`;
  const ensure = () => {
    if (!document.body) return null;
    if (!document.getElementById('demo-style')) {
      const style = document.createElement('style'); style.id = 'demo-style'; style.textContent = CSS;
      (document.head || document.body).appendChild(style);
      const cursor = document.createElement('div'); cursor.id = 'demo-cursor'; document.body.appendChild(cursor);
      const caption = document.createElement('div'); caption.id = 'demo-caption'; document.body.appendChild(caption);
    }
    return true;
  };
  document.addEventListener('DOMContentLoaded', ensure);
  addEventListener('mousemove', e => { if (!ensure()) return; const c = document.getElementById('demo-cursor');
    c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px'; }, true);
  addEventListener('mousedown', () => ensure() && document.getElementById('demo-cursor').classList.add('down'), true);
  addEventListener('mouseup', () => ensure() && document.getElementById('demo-cursor').classList.remove('down'), true);
  window.__caption = text => { if (!ensure()) return; const c = document.getElementById('demo-caption');
    c.textContent = text; c.style.opacity = text ? 1 : 0; };
  window.__ring = (selector, ms) => {
    ensure();
    const target = document.querySelector(selector);
    if (!target) return;
    target.scrollIntoView({block: 'center', behavior: 'smooth'});
    setTimeout(() => {
      const r = target.getBoundingClientRect(), ring = document.createElement('div');
      ring.className = 'demo-ring';
      Object.assign(ring.style, {left: r.left - 6 + 'px', top: r.top - 6 + 'px', width: r.width + 12 + 'px', height: r.height + 12 + 'px'});
      document.body.appendChild(ring);
      setTimeout(() => { ring.style.opacity = 0; setTimeout(() => ring.remove(), 400); }, ms);
    }, 400);
  };
  window.__card = (title, sub) => {
    ensure();
    let card = document.getElementById('demo-card');
    if (!title) { if (card) card.remove(); return; }
    if (!card) { card = document.createElement('div'); card.id = 'demo-card'; document.body.appendChild(card); }
    card.replaceChildren();
    const h = document.createElement('h1'); h.textContent = title;
    const p = document.createElement('p'); p.textContent = sub || '';
    card.append(h, p);
  };
})();
"""




TERMINAL = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>Terminal</title><style>
body{margin:0;background:#0d1117;color:#c9d1d9;font:17px/1.5 ui-monospace,Menlo,monospace}
#bar{background:#161b22;padding:10px 16px;color:#8b949e;font:14px system-ui;border-bottom:1px solid #30363d}
#t{padding:18px 26px 140px;white-space:pre-wrap}
.cmd{color:#7ee787}.cmd:before{content:"$ ";color:#8b949e}.pass{color:#3fb950;font-weight:700}
.fail{color:#ff7b72;font-weight:700}.note{color:#d2a8ff}.dim{color:#8b949e}
</style></head><body><div id="bar">netops-incident-agent — terminal</div><div id="t"></div><script>
window.addLine=(text,cls)=>{const d=document.createElement('div');d.textContent=text;if(cls)d.className=cls;
document.getElementById('t').appendChild(d);window.scrollTo(0,document.body.scrollHeight);return d;};
window.clearTerm=()=>{document.getElementById('t').replaceChildren();};
window.spin=(label)=>{const d=addLine('','dim');const s=Date.now();const f='⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏';let i=0;
 const h=setInterval(()=>{d.textContent=f[i++%10]+' '+label+'  '+((Date.now()-s)/1000).toFixed(0)+'s';},120);
 window.stopSpin=()=>{clearInterval(h);d.remove();};};
</script></body></html>"""



class Screencast:
    """Captures frames straight from Chrome (DevTools screencast) with their timestamps.

    Restarted after each page change, because some sites (Gmail, Zoho) swap the page's renderer when they load."""

    def __init__(self, page, folder: Path):
        self.page, self.folder, self.frames, self.cdp = page, folder, [], None
        self.start()

    def start(self):
        if self.cdp:
            self.stop_cast()
        self.cdp = self.page.context.new_cdp_session(self.page)
        self.cdp.on("Page.screencastFrame", self._frame)
        self.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 90, "maxWidth": W, "maxHeight": H,
                                               "everyNthFrame": 1})

    def _frame(self, event):
        path = self.folder / f"f{len(self.frames):06d}.jpg"
        path.write_bytes(base64.b64decode(event["data"]))
        self.frames.append((event["metadata"]["timestamp"], path))
        try:
            self.cdp.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})
        except Exception:
            pass

    def stop_cast(self):
        try:
            self.cdp.send("Page.stopScreencast")
            self.cdp.detach()
        except Exception:
            pass

    def stop(self):
        self.stopped_at = time.time()                # the last frame stays on screen until here
        self.stop_cast()


def encode(frames: list, mp4: Path, end: float) -> None:
    """Chrome only sends a frame when the screen changes, so each frame is shown until the next one arrives."""
    import imageio_ffmpeg
    concat = mp4.parent / "frames.txt"
    lines = []
    for (stamp, path), (next_stamp, _) in zip(frames, frames[1:] + [(max(end, frames[-1][0] + 0.5), None)]):
        lines += [f"file '{path.resolve()}'", f"duration {max(next_stamp - stamp, 0.001):.3f}"]
    lines.append(f"file '{frames[-1][1].resolve()}'")
    concat.write_text("\n".join(lines) + "\n", encoding="utf-8")
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                    "-i", str(concat), "-vf", f"scale={W}:{H}:force_original_aspect_ratio=decrease,"
                    f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,fps=30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(mp4)], check=True)




class Director:
    def __init__(self, page, cast, pace: float):
        self.page, self.cast, self.pace, self.start, self.timeline = page, cast, pace, time.monotonic(), []

    def wait(self, seconds: float):
        self.page.wait_for_timeout(int(seconds * 1000 * self.pace))

    def goto(self, url: str, settle: float = 3.0):
        self.page.goto(url, wait_until="domcontentloaded")
        self.cast.start()
        self.wait(settle)

    def scene(self, caption: str, narration: str = ""):
        stamp = time.monotonic() - self.start
        self.timeline.append(f"{int(stamp // 60)}:{stamp % 60:04.1f}  {caption}" + (f"\n        SAY: {narration}" if narration else ""))
        try:
            self.page.evaluate("t => window.__caption && window.__caption(t)", caption)
        except Exception:
            pass

    def ring(self, selector: str, seconds: float = 2.5):
        self.page.evaluate("([s, ms]) => window.__ring(s, ms)", [selector, int(seconds * 1000 * self.pace)])
        self.wait(seconds)

    def card(self, title: str, sub: str, seconds: float):
        self.page.evaluate("([t, s]) => window.__card(t, s)", [title, sub])
        self.wait(seconds)
        self.page.evaluate("() => window.__card(null)")

    def line(self, text: str, cls: str = "", pause: float = 0.08):
        self.page.evaluate("([t, c]) => addLine(t, c)", [text, cls])
        self.page.wait_for_timeout(int(pause * 1000 * self.pace))

    def terminal(self):
        page_file = OUT / "terminal.html"
        page_file.write_text(TERMINAL, encoding="utf-8")
        self.goto(page_file.as_uri(), 0.5)


def short(value, limit: int = 90) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def signed_in(page) -> bool:
    return not any(p in page.url for p in ("signin", "/login", "id.atlassian.com", "slack.com/get-started"))


def launch(p):
    return p.chromium.launch_persistent_context(
        str(PROFILE), channel="chrome", headless=False, viewport={"width": W, "height": H}, bypass_csp=True,
        args=[f"--window-size={W},{H + 120}", "--disable-blink-features=AutomationControlled"],
        ignore_default_args=["--enable-automation"])


def check_ready(env) -> list[str]:
    problems = [f"{k} missing in .env" for k in ("NETOPS_API_KEY", "SLACK_BOT_TOKEN", "SLACK_CHANNEL",
                                                 "SLACK_SIGNING_SECRET", "JIRA_BASE_URL") if not env.get(k)]
    try:
        httpx.get(f"{API}/health", timeout=3).raise_for_status()
    except httpx.HTTPError:
        problems.append(f"the agent is not running on {API} (uvicorn netops.api:app --port 8020)")
        return problems
    problems += check_tunnel()
    return problems


def check_tunnel() -> list[str]:
    """Slack's Approve click travels through a tunnel to this machine; a dead tunnel makes the click fail.
    TUNNEL_URL (e.g. a localhost.run or ngrok address) is checked if set; otherwise cloudflared is looked up."""
    if os.getenv("TUNNEL_URL"):
        url = os.environ["TUNNEL_URL"].rstrip("/")
        try:
            httpx.get(f"{url}/health", timeout=8).raise_for_status()
        except httpx.HTTPError:
            return [f"the tunnel {url} does not answer"]
        print(f"tunnel ok: {url}  (the Slack app's Request URL must be {url}/slack/actions)")
        return []
    for port in range(20241, 20246):
        try:
            host = httpx.get(f"http://127.0.0.1:{port}/quicktunnel", timeout=2).json()["hostname"]
            break
        except (httpx.HTTPError, ValueError, KeyError):
            continue
    else:
        return ["the cloudflared tunnel is not running (cloudflared tunnel --url http://localhost:8020)"]
    try:
        httpx.get(f"https://{host}/health", timeout=8).raise_for_status()
    except httpx.HTTPError:
        return [f"the tunnel https://{host} does not answer: restart cloudflared, wait a minute, and set the new "
                "address + /slack/actions as the Slack app's Interactivity Request URL"]
    print(f"tunnel ok: https://{host}  (the Slack app's Request URL must be https://{host}/slack/actions)")
    return []


def record(pace: float, slack_team: str) -> Path:
    env = os.environ
    problems = check_ready(env)
    if problems:
        raise SystemExit("Not ready:\n  " + "\n  ".join(problems))
    headers = {"X-API-Key": env["NETOPS_API_KEY"]}
    OUT.mkdir(parents=True, exist_ok=True)
    raw_dir = OUT / "frames"
    shutil.rmtree(raw_dir, ignore_errors=True)
    raw_dir.mkdir()
    slack_url = f"https://app.slack.com/client/{slack_team}/{env['SLACK_CHANNEL']}"

    with sync_playwright() as p:
        context = launch(p)
        context.add_init_script(OVERLAY)
        page = context.pages[0] if context.pages else context.new_page()
        (OUT / "terminal.html").write_text(TERMINAL, encoding="utf-8")
        page.goto((OUT / "terminal.html").as_uri())
        cast = Screencast(page, raw_dir)
        d = Director(page, cast, pace)

        d.card("Agentic Network Incident Assistant",
               "ML detection · GPT investigation with read-only tools · human approval in Slack · Jira\n"
               "live demo · simulated telecom network", 4.0)

        d.scene("A fiber is cut: 4 customer sites lose service", "It's 3 AM and a fiber is cut. Four customer sites go dark.")
        d.line(f"POST /simulate  {{scenario: {SCENARIO}}}", "cmd")
        sim = httpx.post(f"{API}/simulate", headers=headers, json={"scenario": SCENARIO, "seed": 7}, timeout=60).json()
        incident = sim["incidents"][0]
        d.wait(0.8)
        d.scene("ML detects the anomalies and correlates 7 alarms into ONE incident",
                "Machine learning spots the anomalies, and the topology turns seven alarms into one incident with a suspected root.")
        d.line(f"{incident['id']}  severity {incident['severity']}  blast radius {incident['blast_radius']} sites  "
               f"suspected root: {incident['suspected_root']}", "pass")
        for evidence in incident.get("evidence", [])[:3]:
            d.line(f"  evidence: {short(evidence, 110)}", "dim", 0.3)
        d.wait(2.5)

        d.scene("The GPT agent investigates — read-only tools only, it cannot change anything",
                "Now the agent investigates. Every tool it has is read-only, so it can look but never touch.")
        d.line(f"POST /incidents/{incident['id']}/investigate", "cmd")
        d.page.evaluate("s => spin(s)", "agent investigating with read-only tools")
        state = httpx.post(f"{API}/incidents/{incident['id']}/investigate", headers=headers, timeout=180).json()
        d.page.evaluate("() => stopSpin()")
        for call in state.get("tool_calls", []):
            d.line(f"  {call['id']}  {call['tool']}({short(call['args'], 70)})", "", 0.45)
        hypothesis = state.get("hypothesis") or {}
        d.wait(1.0)
        d.scene("Diagnosis + evidence it must cite; plain code checks every claim and action",
                "It concludes a fiber cut, citing the tool results it used. Then plain code checks it: fake evidence or "
                "actions outside the runbook are dropped.")
        d.line(f"root cause: {hypothesis.get('root_cause')} on {hypothesis.get('device')}  "
               f"confidence {hypothesis.get('confidence')}  runbook: {hypothesis.get('runbook')}", "pass")
        d.line(f"cites evidence: {hypothesis.get('evidence')}", "dim")
        for note in state.get("validation_notes") or ["validation: all checks passed"]:
            d.line(f"  {note}", "note")
        for action in state.get("actions", []):
            d.line(f"  allowed: {action['action']} {short(action['args'], 60)}  risk {action.get('risk')}", "")
        d.line(f"awaiting_approval: {state.get('awaiting_approval')}", "fail" if state.get("awaiting_approval") else "")
        d.wait(3.0)

        d.goto(slack_url, 6.0)
        if not signed_in(page):
            raise SystemExit("Slack wants a sign-in in the recording window: run  python demo/record_demo.py --setup")
        d.scene("P1 with risky actions: the workflow PAUSES and asks a human in Slack",
                "Because it's a P1 with risky actions, the workflow pauses and asks a human in Slack.")
        outcomes_before = page.get_by_text(re.compile(r"approved by")).count()
        approve = page.locator("button:has-text('Approve')").last
        approve.wait_for(timeout=30_000)
        approve.scroll_into_view_if_needed()
        d.wait(4.0)
        d.scene("I approve — the click is signature-checked, then the paused workflow resumes", "I approve it.")
        box = approve.bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=25)
        d.wait(0.6)
        approve.click()
        deadline = time.time() + 45
        while page.get_by_text(re.compile(r"approved by")).count() <= outcomes_before:
            if time.time() > deadline:
                context.close()
                raise SystemExit("Slack's Approve click did not reach the agent (Slack shows a warning sign next to "
                                 "the buttons). Check the tunnel and the Slack Request URL, then record again.")
            page.wait_for_timeout(500)
        d.wait(1.0)
        d.scene("Traffic rerouted, technician dispatched, resolved — and the buttons are gone",
                "Traffic is rerouted, a technician is on the way, the incident is resolved, and the buttons are replaced so nobody approves twice.")
        d.wait(5.0)

        report = ""
        for _ in range(30):
            response = httpx.get(f"{API}/incidents/{incident['id']}/report", headers=headers, timeout=30)
            if response.status_code == 200:
                report = response.text
                break
            time.sleep(1)
        ticket = (re.search(r"Ticket: (\S+)", report) or [None, None])[1]
        if ticket and env.get("JIRA_BASE_URL") and not ticket.startswith(("OPS-", "jira-failed")):
            d.goto(f"{env['JIRA_BASE_URL'].rstrip('/')}/browse/{ticket}", 6.0)
            if signed_in(page):
                d.scene(f"A Jira ticket ({ticket}) with the diagnosis, evidence, priority and labels",
                        "A Jira ticket is opened automatically with the diagnosis and the evidence.")
                d.wait(6.0)

        d.terminal()
        d.scene("…and the postmortem is written for the team", "And the postmortem is written for the team.")
        d.line(f"GET /incidents/{incident['id']}/report", "cmd")
        for text in report.splitlines()[:26]:
            d.line(short(text, 140), "pass" if text.startswith("#") else "", 0.12)
        d.wait(5.0)

        d.scene("")
        d.card("Built for production habits",
               "least-privilege tools · code validates the agent · LangGraph interrupt · signed Slack callbacks\n"
               "stage-by-stage eval on real model runs · MCP server · 43 tests\ngithub.com/aftabsayyed123/netops-incident-agent", 5.0)
        timeline = d.timeline
        cast.stop()
        frames = sorted(cast.frames)
        context.close()

    mp4 = OUT / "netops_demo.mp4"
    encode(frames, mp4, cast.stopped_at)
    shutil.rmtree(raw_dir, ignore_errors=True)
    (OUT / "terminal.html").unlink(missing_ok=True)
    (OUT / "frames.txt").unlink(missing_ok=True)
    (OUT / "timeline.txt").write_text("\n".join(timeline) + "\n", encoding="utf-8")
    return mp4


def setup(slack_team: str) -> None:
    load_dotenv(ROOT / ".env")
    with sync_playwright() as p:
        context = launch(p)
        for url in (f"https://app.slack.com/client/{slack_team}", os.getenv("JIRA_BASE_URL") or "https://start.atlassian.com"):
            context.new_page().goto(url)
        input("Sign in to Slack and Jira in the Chrome window, then press Enter here… ")
        context.close()
    print("Saved. Now run:  python demo/record_demo.py --pace 1.3")


def main() -> None:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser()
    parser.add_argument("--setup", action="store_true", help="one-time: sign in to Slack and Jira")
    parser.add_argument("--pace", type=float, default=1.0)
    parser.add_argument("--tunnel-url", help="public tunnel address if not cloudflared, e.g. https://abc.lhr.life")
    parser.add_argument("--slack-team", default=os.getenv("SLACK_TEAM_ID", ""),
                        help="Slack workspace id (T…), from the Slack web address app.slack.com/client/T…/")
    args = parser.parse_args()
    if not args.slack_team:
        raise SystemExit("Set SLACK_TEAM_ID in .env (the T… part of your Slack web address)")
    if args.tunnel_url:
        os.environ["TUNNEL_URL"] = args.tunnel_url
    if args.setup:
        return setup(args.slack_team)
    video = record(args.pace, args.slack_team)
    print(f"Video:    {video}\nTimeline: {OUT / 'timeline.txt'}")


if __name__ == "__main__":
    main()
