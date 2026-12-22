"""`wh tui`: the user's willhaben chats and own ads in the terminal (curses, standard library). Read, reply, change a
price. Nothing goes out without a second, explicit `y` on a screen that shows exactly what will be sent or saved.

The App class holds the state and handles keys without drawing, so the tests drive it with fake data; draw() puts
it on the screen.
"""
import curses
import os
import textwrap

import account

ESC, TAB = 27, 9
ENTER = (10, 13, curses.KEY_ENTER)
CTRL_C, CTRL_D, CTRL_S, CTRL_U = 3, 4, 19, 21
BACKSPACE = (curses.KEY_BACKSPACE, 127, 8)
UP, DOWN = (curses.KEY_UP, "k"), (curses.KEY_DOWN, "j")
PGUP, PGDN = (curses.KEY_PPAGE,), (curses.KEY_NPAGE, " ")

# colour roles; true black ground, white and grey text, Rosé Pine Moon only for errors, warnings and links
WHITE, GREY, DIM, SEL, ERR, WARN, LINK = range(1, 8)
PALETTE = {  # role: (256-colour, 8-colour fallback)
    WHITE: (255, curses.COLOR_WHITE), GREY: (250, curses.COLOR_WHITE), DIM: (244, curses.COLOR_WHITE),
    SEL: (255, curses.COLOR_WHITE), ERR: (211, curses.COLOR_RED), WARN: (222, curses.COLOR_YELLOW),
    LINK: (183, curses.COLOR_MAGENTA),
}
RGB = {ERR: (0xeb, 0x6f, 0x92), WARN: (0xf6, 0xc1, 0x77), LINK: (0xc4, 0xa7, 0xe7)}   # love, gold, iris


class Editor:
    """A small text box: type, Backspace, Enter for a new line (unless single-line), Ctrl+U clears."""
    def __init__(self, text="", single=False, allowed=None):
        self.text, self.single, self.allowed = text, single, allowed

    def key(self, k):
        """'done', 'cancel' or None (still editing)."""
        if k in (ESC, CTRL_C):
            return "cancel"
        if k in (CTRL_D, CTRL_S) or (self.single and k in ENTER):
            return "done"
        if k in BACKSPACE or k in ("\x7f", "\b"):
            self.text = self.text[:-1]
        elif k == CTRL_U or k == "\x15":
            self.text = ""
        elif k in ENTER:
            self.text += "\n"
        elif isinstance(k, str) and len(k) == 1 and k.isprintable():
            if self.allowed is None or k in self.allowed:
                self.text += k
        return None


class App:
    def __init__(self, client, api=account):
        self.c, self.api = client, api
        self.tab = "chats"                      # chats | ads
        self.view = "list"                      # list | chat
        self.rows = {"chats": [], "ads": []}
        self.sel = {"chats": 0, "ads": 0}
        self.waiting_only = False
        self.chat, self.msgs, self.scroll = None, [], 0
        self.editor = None                      # an Editor while typing a reply or a price
        self.editing = None                     # "reply" | "price"
        self.pending = None                     # (title, preview lines, action) waiting for y
        self.status, self.level = "", WHITE
        self.busy = None                        # text shown while a request runs
        self.done = False
        self.paint = lambda: None               # draws the screen now (set by run())

    # ---- data ----

    def call(self, what, fn, *a):
        """(True, result) or (False, None): runs a request with a busy line; an error goes to the status line
        instead of ending the app."""
        self.busy = what
        self.paint()
        try:
            return True, fn(*a)
        except account.AccountError as e:
            self.say(str(e), ERR)
            return False, None
        finally:
            self.busy = None

    def say(self, text, level=WHITE):
        self.status, self.level = text, level

    def load_chats(self):
        ok, convs = self.call("Loading chats", self.api.conversations, self.c, 50)
        if ok:
            self.rows["chats"] = [self.api.chat_row(cv) for cv in convs]
            self.clamp()

    def load_ads(self):
        ok, ads = self.call("Loading your ads", self.api.my_ads, self.c)
        if ok:
            order = {"active": 0, "passive": 1}
            self.rows["ads"] = sorted(ads, key=lambda r: order.get(r["status"], 2))
            self.clamp()

    def visible(self):
        rows = self.rows[self.tab]
        if self.tab == "chats" and self.waiting_only:
            rows = [r for r in rows if r["waiting"] or r["unread"]]
        return rows

    def clamp(self):
        n = len(self.visible())
        self.sel[self.tab] = max(0, min(self.sel[self.tab], n - 1))

    def current(self):
        rows = self.visible()
        return rows[self.sel[self.tab]] if rows else None

    def open_chat(self, row):
        ok, got = self.call("Loading the chat", self.api.messages, self.c, row["id"], 50)
        if ok:
            info, self.msgs = got
            self.chat = self.api.chat_row(info) if info.get("conversation_id") else row
            self.view, self.scroll = "chat", 0

    # ---- actions that change something: always through confirm() ----

    def confirm(self, title, lines, action):
        self.pending = (title, lines, action)

    def start_reply(self):
        if self.chat["blocked"]:
            self.say("This chat is blocked.", WARN)
            return
        self.editor, self.editing = Editor(), "reply"

    def finish_reply(self):
        row, msg = self.chat, self.editor.text
        try:
            msg = self.api.check_message(row, msg)
        except account.AccountError as e:
            self.say(str(e), WARN)
            return
        self.editor, self.editing = None, None

        def send():
            ok, got = self.call("Sending", self.api.send_message, self.c, row["id"], msg)
            if not ok:
                return
            status, why = got
            if status == "sent":
                self.say("Sent to %s." % row["who"])
                self.open_chat(row)
            elif status == "error":
                self.say("willhaben refused the message: %s" % why, ERR)
            else:
                self.say("Not sure it went out (%s). Reload with R before sending it again." % why, WARN)
        self.confirm("Send this message to %s?" % row["who"],
                     ["Ad: %s" % row["ad"], ""] + msg.split("\n"), send)

    def start_price(self):
        ad = self.current()
        if not ad:
            return
        if ad["status"] not in ("active", "passive"):
            self.say("Only live ads can be changed here.", WARN)
            return
        self.editor, self.editing = Editor(str(ad["price"] or ""), single=True, allowed="0123456789"), "price"

    def finish_price(self):
        ad, raw = self.current(), self.editor.text.strip()
        self.editor, self.editing = None, None
        if not raw.isdigit():
            self.say("A price is a whole number of euros.", WARN)
            return
        ok, got = self.call("Loading the ad", self.api.plan_edit, self.c, ad["id"], int(raw))
        if not ok:
            return
        full, new, changes = got
        if not changes:
            self.say("Nothing changes: the ad already has that price.")
            return

        def save():
            ok, status = self.call("Saving and checking", self.api.save_and_check, self.c, ad["id"], full, new)
            if ok:
                self.say(self.api.saved_text(status), WARN if status == "passive" else WHITE)
                self.load_ads()
        self.confirm("Save this change to your ad?", [ad["title"], ""] + changes +
                     ["", "willhaben may review the ad again; it's offline for a few minutes then."], save)

    # ---- keys ----

    def key(self, k):
        if isinstance(k, str) and len(k) == 1 and ord(k) < 32:
            k = ord(k)                                  # get_wch gives control keys as characters
        if self.pending:
            title, lines, action = self.pending
            if k in ("y", "Y"):
                self.pending = None
                action()
            elif k in ("n", "N", ESC, "q", CTRL_C):
                self.pending = None
                self.say("Not sent." if title.startswith("Send") else "Not saved.")
            return
        if self.editor:
            r = self.editor.key(k)
            if r == "cancel":
                self.editor, self.editing = None, None
                self.say("Cancelled.")
            elif r == "done":
                self.finish_reply() if self.editing == "reply" else self.finish_price()
            return
        self.say("")
        if k in ("q", CTRL_C) and self.view == "list":
            self.done = True
        elif self.view == "chat":
            self.chat_key(k)
        else:
            self.list_key(k)

    def list_key(self, k):
        n = len(self.visible())
        if k in UP:
            self.sel[self.tab] = max(0, self.sel[self.tab] - 1)
        elif k in DOWN:
            self.sel[self.tab] = min(max(n - 1, 0), self.sel[self.tab] + 1)
        elif k in (TAB, "1", "2", curses.KEY_BTAB):
            self.tab = "chats" if k == "1" else "ads" if k == "2" else ("ads" if self.tab == "chats" else "chats")
            if not self.rows[self.tab]:
                self.load_ads() if self.tab == "ads" else self.load_chats()
        elif k == "R":
            self.load_ads() if self.tab == "ads" else self.load_chats()
        elif self.tab == "chats" and (k in ENTER or k in (curses.KEY_RIGHT, "l")):
            if self.current():
                self.open_chat(self.current())
        elif self.tab == "chats" and k == "w":
            self.waiting_only = not self.waiting_only
            self.clamp()
        elif self.tab == "ads" and k == "p":
            self.start_price()

    def chat_key(self, k):
        if k in (ESC, "q", curses.KEY_LEFT, "h"):
            self.view, self.chat, self.msgs = "list", None, []
        elif k in UP:
            self.scroll += 1
        elif k in DOWN:
            self.scroll = max(0, self.scroll - 1)
        elif k in PGUP:
            self.scroll += 10
        elif k in PGDN:
            self.scroll = max(0, self.scroll - 10)
        elif k == "r":
            self.start_reply()
        elif k == "R":
            self.open_chat(self.chat)


# ---- drawing ------------------------------------------------------------------------------------------------------

def message_lines(msgs, width, who):
    """[(text, role)] for a chat: a dim header per message, then its wrapped text."""
    out = []
    for m in msgs:
        mine = m.get("is_mine")
        body = account.text(m.get("text")) if m.get("type", "text") == "text" else "[%s]" % m.get("type")
        out.append(("%s  %s" % ("me" if mine else account.cut(who, 24) or "them", account.when(m.get("created_at"))),
                    DIM))
        for para in body.split("\n") or [""]:
            for ln in textwrap.wrap(para, max(width - 2, 10)) or [""]:
                out.append(("  " + ln, GREY if mine else WHITE))
        out.append(("", WHITE))
    return out


def fit(s, n):
    s = (s or "").replace("\n", " ")
    return s if len(s) <= n else s[:max(n - 1, 0)] + "…"


def chat_line(r, width):
    mark = "●" if r["unread"] else " "
    turn = "←" if r["waiting"] else " "
    head = "%s%s %-11s  %-16s  " % (mark, turn, account.when(r["at"]), fit(r["who"], 16))
    ad = fit(r["ad"], 28)
    return fit(head + "%-28s  %s" % (ad, r["last"]), width)


def ad_line(r, width):
    price = ("%s €" % r["price"]) if r["price"] else ""
    return fit("%-8s %8s %6s %4s  %-10s  %s" % (
        r["status"] or "", price, "" if r["views"] is None else r["views"], "" if r["watchers"] is None else
        r["watchers"], (r["end"] or "")[:10], r["title"]), width)


class Screen:
    def __init__(self, scr):
        self.scr = scr
        self.attr = {}
        curses.curs_set(0)
        if curses.has_colors():
            curses.start_color()
            rich = curses.COLORS >= 256
            if curses.can_change_color() and curses.COLORS >= 16:
                curses.init_color(0, 0, 0, 0)                           # true black
                for role, (r, g, b) in RGB.items():
                    curses.init_color(PALETTE[role][0] if rich else PALETTE[role][1],
                                      r * 1000 // 255, g * 1000 // 255, b * 1000 // 255)
            black = 16 if rich else curses.COLOR_BLACK                  # 16 is #000000 in the 256 palette
            for role, (c256, c8) in PALETTE.items():
                fg = c256 if rich else c8
                bg = (236 if rich else curses.COLOR_WHITE) if role == SEL else black
                if role == SEL and not rich:
                    fg = curses.COLOR_BLACK
                curses.init_pair(role, fg, bg)
                self.attr[role] = curses.color_pair(role)
            scr.bkgd(" ", curses.color_pair(WHITE))
        else:
            self.attr = {r: 0 for r in PALETTE}
            self.attr[DIM] = curses.A_DIM

    def put(self, y, x, s, role=WHITE, extra=0):
        h, w = self.scr.getmaxyx()
        if 0 <= y < h and x < w:
            try:
                self.scr.addstr(y, x, s[:max(w - x - (1 if y == h - 1 else 0), 0)], self.attr[role] | extra)
            except curses.error:
                pass

    def draw(self, app):
        scr = self.scr
        scr.erase()
        h, w = scr.getmaxyx()
        unread = sum(r["unread"] for r in app.rows["chats"])
        self.put(0, 1, "wh", WHITE, curses.A_BOLD)
        x = 5
        for name, label in (("chats", "1 Chats"), ("ads", "2 My ads")):
            on = app.tab == name
            self.put(0, x, label, WHITE if on else DIM, curses.A_BOLD if on else 0)
            x += len(label) + 3
        if unread:
            self.put(0, x + 1, "● %d unread" % unread, WHITE)
        if app.tab == "chats" and app.waiting_only:
            self.put(0, max(w - 22, x + 14), "waiting only (w)", DIM)
        self.put(1, 0, "─" * w, DIM)
        body = h - 4
        if app.view == "chat" and app.chat:
            self.draw_chat(app, body, w)
        else:
            self.draw_list(app, body, w)
        self.put(h - 2, 0, "─" * w, DIM)
        if app.busy:
            self.put(h - 1, 1, app.busy + " …", WARN)
        elif app.status:
            self.put(h - 1, 1, app.status, app.level)
        else:
            self.put(h - 1, 1, self.hints(app), DIM)
        if app.editor:
            self.draw_editor(app, h, w)
        if app.pending:
            self.draw_confirm(app, h, w)
        scr.noutrefresh()
        curses.doupdate()

    def hints(self, app):
        if app.view == "chat":
            return "r reply   R reload   ↑↓ scroll   Esc back"
        if app.tab == "chats":
            return "↑↓ move   Enter open   w waiting only   R reload   Tab ads   q quit"
        return "↑↓ move   p change price   R reload   Tab chats   q quit"

    def draw_list(self, app, body, w):
        rows = app.visible()
        if not rows:
            self.put(3, 2, "Nothing here." if not app.busy else "", DIM)
            return
        if app.tab == "ads":
            self.put(2, 2, "%-8s %8s %6s %4s  %-10s  %s" % ("status", "price", "views", "seen", "ends", "title"), DIM)
        top, rows_y = (3 if app.tab == "ads" else 2), body - (1 if app.tab == "ads" else 0)
        sel = app.sel[app.tab]
        first = max(0, min(sel - rows_y // 2, len(rows) - rows_y))
        for i, r in enumerate(rows[first:first + rows_y]):
            y, on = top + i, first + i == sel
            if app.tab == "chats":
                line, role = chat_line(r, w - 3), (WHITE if r["waiting"] or r["unread"] else GREY)
            else:
                line, role = ad_line(r, w - 3), (WHITE if r["status"] == "active" else
                                                 WARN if r["status"] == "passive" else DIM)
            if on:
                self.put(y, 0, " " * w, SEL)
                self.put(y, 0, "›", SEL, curses.A_BOLD)
                self.put(y, 2, line, SEL, curses.A_BOLD)
            else:
                self.put(y, 2, line, role, curses.A_BOLD if r.get("unread") else 0)

    def draw_chat(self, app, body, w):
        c = app.chat
        self.put(2, 1, fit(c["who"], 30), WHITE, curses.A_BOLD)
        price = " · %s €" % c["price"] if c["price"] else ""
        gone = "" if c["ad_status"] in (None, "active") else "  (%s)" % c["ad_status"]
        self.put(2, len(fit(c["who"], 30)) + 3, fit(c["ad"] + price, w - 40) + gone, GREY)
        self.put(3, 1, "willhaben.at/iad/object?adId=%s" % c["ad_id"] if c["ad_id"] else "", LINK)
        lines = message_lines(app.msgs, w - 4, c["who"])
        room = body - 3
        app.scroll = min(app.scroll, max(0, len(lines) - room))
        end = len(lines) - app.scroll
        for i, (text, role) in enumerate(lines[max(0, end - room):end]):
            self.put(5 + i, 1, text, role)
        if not app.msgs:
            self.put(5, 2, "No messages.", DIM)

    def box(self, h, w, height, title, role):
        bw = min(w - 4, 76)
        bh = min(h - 2, height)
        y0, x0 = max(1, (h - bh) // 2), (w - bw) // 2
        for y in range(y0, y0 + bh):
            self.put(y, x0, " " * bw, WHITE)
        self.put(y0, x0, "┌" + "─" * (bw - 2) + "┐", role)
        for y in range(y0 + 1, y0 + bh - 1):
            self.put(y, x0, "│", role)
            self.put(y, x0 + bw - 1, "│", role)
        self.put(y0 + bh - 1, x0, "└" + "─" * (bw - 2) + "┘", role)
        self.put(y0, x0 + 2, " %s " % title, role, curses.A_BOLD)
        return y0, x0, bh, bw

    def draw_editor(self, app, h, w):
        single = app.editor.single
        title = "New price in €" if single else "Reply to %s" % app.chat["who"]
        y0, x0, bh, bw = self.box(h, w, 5 if single else min(h - 2, 16), title, WHITE)
        lines = []
        for para in (app.editor.text + "▏").split("\n"):
            lines += textwrap.wrap(para, bw - 4, drop_whitespace=False) or [""]
        room = bh - 3
        for i, ln in enumerate(lines[-room:]):
            self.put(y0 + 1 + i, x0 + 2, ln, WHITE)
        hint = "Enter: next   Esc: cancel" if single else "Enter: new line   Ctrl+D: done   Esc: cancel"
        self.put(y0 + bh - 2, x0 + 2, hint, DIM)

    def draw_confirm(self, app, h, w):
        title, lines, _ = app.pending
        bw = min(w - 4, 76)
        wrapped = []
        for ln in lines:
            wrapped += textwrap.wrap(ln, bw - 4) or [""]
        y0, x0, bh, bw = self.box(h, w, len(wrapped) + 5, title, WARN)
        room = max(bh - 4, 1)
        if len(wrapped) > room:                             # never let a cut text look like all of it
            wrapped[room - 1:] = ["… %d more lines" % (len(wrapped) - room + 1)]
        for i, ln in enumerate(wrapped):
            self.put(y0 + 1 + i, x0 + 2, ln, WHITE)
        self.put(y0 + bh - 2, x0 + 2, "y: yes   n: no", WARN, curses.A_BOLD)


def run(scr, client):
    try:
        curses.raw()                                     # Ctrl+S and Ctrl+D reach the editor
    except curses.error:
        pass
    scr.keypad(True)
    screen, app = Screen(scr), App(client)
    app.paint = lambda: screen.draw(app)
    app.load_chats()
    while not app.done:
        screen.draw(app)
        try:
            k = scr.get_wch()
        except curses.error:
            continue
        except KeyboardInterrupt:
            k = CTRL_C
        if k == curses.KEY_RESIZE:
            continue
        app.key(k)


def cmd_tui(a):
    import sys
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise account.AccountError("wh tui needs a terminal: start it in a terminal window, not through a pipe or "
                                   "Claude's ! prompt (`wh chats` works there)")
    client = account.Client()                            # fails before curses starts when not logged in
    os.environ.setdefault("ESCDELAY", "25")
    curses.wrapper(run, client)
