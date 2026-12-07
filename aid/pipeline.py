"""The assembly line: one question passes from role to role (rules in roles.py), each seeing only what it needs.

    1. Eyes first, if they attached a screenshot or clearly ask about the screen
    2. Router: picks ONE helper + writes a self-contained TASK (skipped for "hi" / "thanks")
    3. Helper: Googler (search -> facts) | Eyes (look) | Hands (keys) | Terminal (commands) | Coder (code box)
    4. Talker: the chat + the helpers' plain-word notes -> the reply the user sees and hears
    5. Checker: OK, or FIX with a corrected reply (an automatic lint runs first and tells it what it found)

The UI plugs in through Hooks (screenshots, web pages, the yes/no card for commands, live text, the
"under the hood" line). Everything here is English; the UI translates for weak languages.
"""
import re
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import control, i18n, roles, search
from .llm import LLM, REPLY_RESERVE, N_CTX, lang_hint, talker_lang_rule

TALK_STOP = ["\nUser:", "\nAId:", "\nTeam notes:"]
MAX_COMMANDS = 3


@dataclass
class Hooks:
    status: Callable[[str], None] = lambda s: None          # top status line
    trace: Callable[[str], None] = lambda s: None           # small "under the hood" line
    announce: Callable[[str], None] = lambda s: None        # say a short line now ("Let me look...")
    look: Callable[[], Optional[str]] = lambda: None        # screenshot -> data uri (None: not allowed / failed)
    search: Callable[[str, Optional[str]], Optional[list]] = lambda q, p: []  # -> [search.Source], None = stopped
    run: Callable[[str, str], Optional[tuple]] = lambda cmd, why: None    # yes/no card + run -> (code, output)
    draft: Callable[[str], None] = lambda s: None           # the Talker's words as they stream in
    cancelled: Callable[[], bool] = lambda: False


@dataclass
class Result:
    talk: str = ""            # the Talker's (checked) words, English or the user's language
    code: str = ""            # Coder's code, shown in a box under the words
    route: str = "chat"
    task: str = ""
    notes: list = field(default_factory=list)   # team notes the Talker got
    links: list = field(default_factory=list)   # [(n, site, url)]
    actions: list = field(default_factory=list)  # control.Action for the Hands' keys / typing
    checked: str = ""         # "", "ok" or "fixed"
    user_content: str = ""    # what the Talker saw as this question (kept in the chat history)


# ---------------------------------------- small helpers ----------------------------------------
def clean(text: str) -> str:
    """Old chats had tags and code in them: the AI sees plain words only."""
    return control.TAG.sub("", control.CODE.sub("(code box)", control.FENCE.sub("(code box)", text or ""))).strip()


def recent_text(messages: list, n: int = 4, cut: int = 300) -> str:
    """The last few lines of the chat, for the Router: short, without the team's notes (not the whole thing)."""
    lines = []
    for m in [m for m in messages if m["role"] in ("user", "assistant")][-n:]:
        c = " ".join(clean(m["content"].split("\n\nTeam notes:")[0]).split())
        c = c if len(c) <= cut else c[:cut] + "..."
        if m.get("code"):
            c += f" (AId showed this code in a box: {' '.join(m['code'].split())[:150]})"
        lines.append(("User: " if m["role"] == "user" else "AId: ") + c)
    return "\n".join(lines)


def field_of(out: str, name: str, sentences: int = 0) -> str:
    """The text after NAME: on its line. sentences: keep at most this many (small models run on)."""
    m = re.search(rf"^{name}:\s*(.*)$", out, re.M)
    text = m.group(1).strip() if m else ""
    if sentences:
        text = " ".join(re.split(r"(?<=[.!?])\s+", text)[:sentences])
    return text[:400]


def parse_query(out: str, fallback: str) -> tuple[str, Optional[str]]:
    words = field_of("SEARCH: " + out if not out.startswith("SEARCH") else out, "SEARCH").strip('"')
    place = field_of(out, "PLACE").strip('".')
    if not place or place.lower() in ("none", "n/a", "-", "unknown"):
        place = None
    return (words if 2 <= len(words) <= 120 else search.keywords(fallback)), place


CODEISH = control.CODEISH
URL = re.compile(r"https?://\S+|www\.\S+")


def no_sudo(cmd: str) -> str:
    """sudo would wait for a password nobody can type; on Linux pkexec asks in a window instead."""
    if roles.OS_NAME == "Linux":
        return re.sub(r"\bsudo\s+(-\S+\s+)*", "pkexec ", cmd)
    return cmd


def lint(text: str) -> tuple[str, list]:
    """Rule checks before the Checker. -> (tidied text, problems found)."""
    problems = []
    if control.CODE.search(text) or control.FENCE.search(text):
        problems.append("it contains a code block")
    text = control.CODE.sub("", control.FENCE.sub("", control.TAG.sub("", text)))
    if CODEISH.search(text):
        problems.append("it contains a command, code or a file path")
    if URL.search(text):
        problems.append("it contains a web address")
    text = re.sub(r"\*\*|__|^#+\s*", "", text, flags=re.M)  # markdown: just drop it
    text = re.sub(r"^\s*AId:\s*", "", text).replace("`", "")
    if len(re.findall(r"[.!?](\s|$)", text)) > 6:
        problems.append("it is long")
    return text.strip(), problems


# ---------------------------------------- the line ----------------------------------------
class Pipeline:
    def __init__(self, llm: LLM, hooks: Hooks, web: bool = True, check: bool = True):
        self.llm, self.h, self.web, self.check = llm, hooks, web, check
        self.steps: list = []

    # "under the hood" line: Router → search › Googler: “…” › Talker › Checker ✓
    def step(self, text: str, replace_last: bool = False):
        if replace_last and self.steps:
            self.steps[-1] = text
        else:
            self.steps.append(text)
        self.h.trace(" › ".join(self.steps))

    def ask(self, role, system, turns, **kw):
        return self.llm.ask(role, system, turns, cancelled=self.h.cancelled, **kw)

    def run(self, messages: list, text_en: str, uri: Optional[str] = None, lang: Optional[str] = None,
            strict: bool = True) -> Result:
        """messages: the chat so far (chats.Chat.messages). text_en: the new question (English when translated).
        uri: screenshot they attached. lang: reply language when they switched to another one."""
        h, r = self.h, Result(task=text_en)
        stop = h.cancelled
        looked = False
        chit = bool(control.CHIT_CHAT.match(text_en.strip()))

        # 1. eyes first when the question comes with (or is clearly about) the screen
        if uri or (not chit and control.ABOUT_SCREEN.search(text_en)):
            if not uri:
                h.announce(i18n.t("Let me look at your screen. This takes a moment."))
                uri = h.look()
            looked = True
            if uri and not stop():
                r.notes.append(self.eyes(text_en, uri))
            elif not uri:
                r.notes.append("Eyes: they didn't let AId look at the screen, or the screenshot failed.")
        if stop():
            return r

        # 2. router
        if chit:
            r.route = "chat"
            self.step("Router → chat (small talk)")
        else:
            r.route, r.task = self.route(messages, text_en, looked, r.notes)
        if self.web and r.route == "chat" and search.wants(text_en):
            r.route = "search"  # clearly about something current
        if stop():
            return r

        # 3. the helper
        try:
            if r.route == "search":
                self.googler(r)
            elif r.route == "look" and not looked:
                h.announce(i18n.t("Let me look at your screen. This takes a moment."))
                uri = h.look()
                r.notes.append(self.eyes(r.task, uri) if uri else
                               "Eyes: they didn't let AId look at the screen, or the screenshot failed.")
            elif r.route == "do":
                self.hands(r, messages, text_en, strict)
            elif r.route == "run":
                self.terminal(r)
            elif r.route == "code":
                self.coder(r, messages)
        except Exception as e:  # a helper broke: the Talker still answers, honestly
            if stop():
                return r
            r.notes.append(f"The {r.route} helper ran into a problem ({e}). Nothing was done.")
        if stop():
            return r

        # 4. talker
        draft = self.talker(r, messages, text_en, lang)
        if stop() or not draft:
            r.talk = draft
            return r

        # 5. checker
        r.talk = self.checker(r, text_en, draft, lang) if self.check and not chit else lint(draft)[0]
        return r

    # ---------------------------------------- the roles ----------------------------------------
    def route(self, messages, text_en, looked, notes) -> tuple[str, str]:
        self.step("Router…")
        rules, routes = roles.router(self.web, looked)
        out = self.ask("router", rules, [("user", router_input(messages, text_en, notes))],
                       grammar=roles.router_grammar(routes), max_tokens=120, temperature=0.0)
        route = field_of(out, "ROUTE")
        task = field_of(out, "TASK", 2) or text_en
        if route not in routes:
            route = "chat"
        self.step(f"Router → {route}", replace_last=True)
        return route, task

    def eyes(self, task: str, uri: str) -> str:
        self.step("Eyes: looking…")
        self.h.status(i18n.t("Looking at your screen... this takes a moment"))
        seen = self.llm.see(roles.fill(roles.EYES), f"Task: {task}", uri, self.h.cancelled)
        self.step("Eyes ✓", replace_last=True)
        return "Eyes see on the screen:\n" + (seen or "(nothing clear)")

    def googler(self, r: Result):
        h = self.h
        h.announce(i18n.t("Let me look that up."))
        self.step("Googler: search words…")
        h.status(i18n.t("Working out what to search..."))
        out = self.ask("googler_query", roles.fill(roles.GOOGLER_QUERY), [("user", f"Task: {r.task}")],
                       grammar=roles.GRAMMARS["googler_query"], max_tokens=60, temperature=0.0)
        query, place = parse_query(out, r.task)
        if place and not search.WEATHER.search(query + " " + r.task):
            place = None  # a town only matters for the weather
        self.step(f"Googler: “{query}”" + (f" ({place})" if place else ""), replace_last=True)
        found = h.search(query, place)
        if found is None or h.cancelled():
            return
        if not found:
            self.step("no results")
            r.notes.append("Googler: the web search found nothing (maybe there is no internet).")
            return
        self.step(f"read {len(found)} sites")
        self.step("Googler: facts…")
        h.status(i18n.t("Reading what I found..."))
        facts = self.ask("googler_facts", roles.fill(roles.GOOGLER_FACTS),
                         [("user", f"Task: {r.task}\n\n{search.as_context(query, found)}")],
                         prefill="FACTS:\n", max_tokens=320, temperature=0.1).strip()
        self.step("Googler ✓", replace_last=True)
        r.notes.append(f"Googler searched the web for \"{query}\" and found:\n{facts or 'NOT FOUND'}")
        cited = {int(n) for n in re.findall(r"\[(\d+)\]", facts)}
        r.links = [(i, s.site, s.url) for i, s in enumerate(found, 1) if i in cited] or \
                  [(i, s.site, s.url) for i, s in enumerate(found[:4], 1)]

    def hands(self, r: Result, messages, text_en, strict):
        self.step("Hands…")
        screen = "\n".join(n for n in r.notes if n.startswith("Eyes"))
        out = self.ask("hands", roles.hands(), [("user", f"Task: {r.task}" + (f"\n\n{screen}" if screen else ""))],
                       grammar=roles.GRAMMARS["hands"], max_tokens=160, temperature=0.0)
        tags = "\n".join(f"[{m.group(1)}: {m.group(2)}]" for m in re.finditer(r"^(KEYS|TYPE): (.+)$", out, re.M))
        # safety net: typing only if the user's own words asked for it (not the Router's task)
        asked = " ".join([m["content"] for m in messages[-4:] if m["role"] == "user"][-1:] + [text_en])
        r.actions = control.parse(tags, asked, strict, text_en) if tags else []
        if any(a.kind == "type" and CODEISH.search(a.value) for a in r.actions):
            r.actions = []  # typing a command somewhere to run it would skip the Terminal's yes/no question
        if r.actions:
            steps = "; ".join(a.describe() for a in r.actions)
            r.notes.append(f"Hands will now: {steps}. This is happening now: say in a few words what you're doing "
                           f"(like \"Copying it now.\"), never that you can't.")
            self.step(f"Hands: {len(r.actions)} step{'s' * (len(r.actions) > 1)}", replace_last=True)
        else:
            r.notes.append("Hands: this can't be done with keys and typing (or it wasn't clearly asked for), "
                           "so nothing will be pressed.")
            self.step("Hands: nothing to do", replace_last=True)

    def terminal(self, r: Result):
        h = self.h
        self.step("Terminal…")
        out = self.ask("terminal", roles.terminal(), [("user", f"Task: {r.task}")],
                       grammar=roles.GRAMMARS["terminal"], max_tokens=200, temperature=0.0)
        why, cmd = field_of(out, "EXPLAIN", 1), field_of(out, "COMMAND")
        cmd = no_sudo(cmd)
        log = []
        for n in range(MAX_COMMANDS):
            if not cmd or cmd.upper() == "NONE":
                r.notes.append(f"Terminal: no safe command can do this. {why}".strip())
                self.step("Terminal: no safe command", replace_last=n == 0)
                return
            self.step("asking you" if n == 0 else "asking again", replace_last=n == 0)
            res = h.run(cmd, why)
            if res is None:
                if not h.cancelled():
                    r.notes.append(f"Terminal wanted to: {why} They said no, so nothing ran.")
                    self.step("you said no")
                return
            code, output = res
            self.step(f"ran (exit {code})")
            log.append(f"Command {n + 1}: {cmd}\nExit code: {code}\nOutput:\n{output or '(no output)'}")
            self.step("Terminal: reading output…")
            out = self.ask("terminal_result", roles.terminal(result=True),
                           [("user", f"Task: {r.task}\n\n" + "\n\n".join(log))],
                           grammar=roles.GRAMMARS["terminal_result"], max_tokens=220, temperature=0.0)
            if out.startswith("DONE") or n == MAX_COMMANDS - 1:
                result = field_of(out, "RESULT", 2) or "It finished, but the result isn't clear."
                r.notes.append(f"Terminal: {why} (they said yes). Result: {result} Tell them this result in plain words.")
                self.step("Terminal ✓", replace_last=True)
                return
            why, cmd = field_of(out, "EXPLAIN", 1), no_sudo(field_of(out, "COMMAND"))
            self.step("Terminal: one more", replace_last=True)

    def coder(self, r: Result, messages):
        self.step("Coder…")
        last = next((m.get("code") for m in reversed(messages) if m.get("code")), "")
        ctx = f"\n\nCode shown earlier in this chat (change it if the task is about it):\n{last}" if last else ""
        out = self.ask("coder", roles.fill(roles.CODER), [("user", f"Task: {r.task}{ctx}")], prefill="ABOUT:",
                       stop=["[/CODE]"], max_tokens=900, temperature=0.2)
        about = " ".join(re.split(r"(?<=[.!?])\s+", out.split("\n", 1)[0].strip().replace("`", ""))[:1])
        body = out.split("\n", 1)[1] if "\n" in out else ""
        body = re.sub(r"^\s*\[CODE\]\s*\n?", "", body)
        body = control.FENCE.sub(lambda m: m.group(1), body).strip("\n").rstrip()
        r.code = body
        if body:
            r.notes.append(f"Coder made this: {about} It is shown in a box with a Copy button right under your "
                           f"words. Don't write any code yourself; introduce it in one short sentence, like \"Here is a script that ...\".")
            self.step("Coder ✓", replace_last=True)
        else:
            r.notes.append("Coder: couldn't write it.")
            self.step("Coder: nothing", replace_last=True)

    def talker(self, r: Result, messages, text_en, lang) -> str:
        self.step("Talker…")
        self.h.status(i18n.t("Answering..."))
        system = roles.fill(roles.TALKER, lang=talker_lang_rule())
        r.user_content = text_en + (("\n\nTeam notes:\n" + "\n".join(r.notes)) if r.notes else "")
        now = r.user_content + lang_hint(lang)
        turns = self.fit(system, history_turns(messages), now)
        out = self.ask("talker", system, turns + [("user", now)], max_tokens=REPLY_RESERVE, temperature=0.3,
                       stop=TALK_STOP, on_text=lambda s: self.h.draft(lint(s)[0]), keep="talker:chat")
        self.step("Talker ✓", replace_last=True)
        return out.strip()

    def fit(self, system, turns, now) -> list:
        """As many recent turns as fit next to the rules, the new question and room for the answer."""
        budget = N_CTX - REPLY_RESERVE - self.llm.count(system) - self.llm.count(now) - 64
        out = []
        for role, text in reversed(turns):
            budget -= self.llm.count(text) + 8
            if budget < 0:
                break
            out.append((role, text))
        out.reverse()
        while out and out[0][0] != "user":  # never start mid-turn
            out.pop(0)
        return out

    def checker(self, r: Result, text_en, draft, lang) -> str:
        tidy, problems = lint(draft)
        self.step("Checker…")
        self.h.status(i18n.t("Double-checking the answer..."))
        code = lang if lang in i18n.LANGS else i18n.lang()
        name = i18n.english_name(code) if i18n.native(code) else "English"
        msg = (f"User's message: {text_en}\nTask: {r.task}\nTeam notes:\n" + ("\n".join(r.notes) or "(none)")
               + (f"\n\nAutomatic check found: {'; '.join(problems)}." if problems else "")
               + f"\n\nTalker's reply:\n{tidy}")
        out = self.ask("checker", roles.fill(roles.CHECKER, lang=name), [("user", msg)],
                       grammar=roles.GRAMMARS["checker_fix" if problems else "checker"],  # lint found it: must fix
                       max_tokens=400, temperature=0.0).strip()
        if out.startswith("FIX:"):
            fixed, still = lint(out[4:].strip())
            if fixed and len(fixed) < 3 * len(tidy) + 300 and len(still) <= max(0, len(problems) - 1):
                r.checked = "fixed"
                self.step("Checker: fixed it", replace_last=True)
                return fixed
        r.checked = "ok"
        self.step("Checker ✓", replace_last=True)
        return tidy


def router_input(messages, text_en, notes) -> str:
    ctx = recent_text(messages)
    return ((f"Conversation so far (oldest first):\n{ctx}\n\n" if ctx else "")
            + ("\n".join(notes) + "\n\n" if notes else "")
            + f"Newest message: \"{text_en}\"")


def history_turns(messages) -> list:
    """The chat as the Talker saw it (same text every time, so its saved state keeps matching)."""
    out = []
    for m in messages:
        if m["role"] == "user":
            out.append(("user", m["content"]))
        elif m["role"] == "assistant":
            out.append(("assistant", clean(m["content"]) if ("[" in m["content"] or "`" in m["content"])
                        else m["content"]))
    return out


def all_rules(web: bool = True) -> dict:
    """Every role's rules, for reading them all once at start."""
    return {"router": roles.router(web, False)[0], "talker": roles.fill(roles.TALKER, lang=talker_lang_rule()),
            "googler_query": roles.fill(roles.GOOGLER_QUERY), "googler_facts": roles.fill(roles.GOOGLER_FACTS),
            "hands": roles.hands(), "terminal": roles.terminal(), "terminal_result": roles.terminal(result=True),
            "coder": roles.fill(roles.CODER), "checker": roles.fill(roles.CHECKER, lang=i18n.english_name()
                                                                    if i18n.native() else "English")}


def prewarm_chat(llm: LLM, messages: list):
    """After loading / opening a chat: the Talker reads the conversation so far and keeps it."""
    llm.prewarm("talker", roles.fill(roles.TALKER, lang=talker_lang_rule()), history_turns(messages), keep="talker:chat")


def prewarm(llm: LLM, messages: list, partial: str, web: bool = True):
    """While they type: let the Router read along."""
    rules, _ = roles.router(web, False)
    llm.prewarm("router", rules, [("user", router_input(messages, partial, []).rsplit('"', 1)[0])])
