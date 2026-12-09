#!/usr/bin/env bash
# Installs or updates wh and its Claude skill (macOS or Linux). Run it again to update.
#   curl -fsSL https://raw.githubusercontent.com/Qantrex/wh/main/install.sh | bash
set -euo pipefail

DIR="${WH_DIR:-$HOME/Projects/wh}"
REPO="${WH_REPO:-https://github.com/Qantrex/wh}"
BIN="$HOME/.local/bin"
CONF="$HOME/.config/wh/config.toml"

say() { printf '\033[1m%s\033[0m\n' "$*"; }
die() { printf 'wh install: %s\n' "$*" >&2; exit 1; }

# git (on a Mac it comes with the Command Line Tools)
if ! git --version >/dev/null 2>&1; then
  if [ "$(uname)" = Darwin ]; then
    xcode-select --install 2>/dev/null || true
    die "git is missing. A window to install the Command Line Tools should be open: finish it, then run this command again."
  fi
  die "git is missing. Install it, then run this command again."
fi

# Python 3.11+ (macOS ships 3.9, which is too old). wh finds a newer one by itself even when python3 is the old one.
PY_PKG="https://www.python.org/ftp/python/3.13.9/python-3.13.9-macos11.pkg"
new_python() {
  for p in python3 python3.15 python3.14 python3.13 python3.12 python3.11 /opt/homebrew/bin/python3 \
           /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3; do
    if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
      return 0
    fi
  done
  return 1
}
if ! new_python; then
  BREW=""
  for b in brew /opt/homebrew/bin/brew /usr/local/bin/brew; do
    command -v "$b" >/dev/null 2>&1 && { BREW="$b"; break; }
  done
  if [ -n "$BREW" ]; then
    say "Installing a current Python with Homebrew (yours is older than 3.11) ..."
    "$BREW" install python
    hash -r
  elif [ "$(uname)" = Darwin ]; then
    say "Downloading the Python installer from python.org ..."
    PKG="${TMPDIR:-/tmp}/wh-python.pkg"
    curl -fsSL -o "$PKG" "$PY_PKG" || die "could not download $PY_PKG: install Python 3.11+ from python.org, then run this command again."
    open "$PKG"
    die "The Python installer is open: click through it, then run this command again."
  fi
  new_python || die "wh needs Python 3.11 or newer. Install it (brew install python, or python.org), open a new terminal and run this command again."
fi

# the code and the skill
if [ -d "$DIR/.git" ]; then
  say "Updating $DIR ..."
  git -C "$DIR" pull --ff-only -q
else
  [ -e "$DIR" ] && die "$DIR exists but is not a git clone. Move it away or set WH_DIR=/another/path."
  say "Downloading wh to $DIR ..."
  mkdir -p "$(dirname "$DIR")"
  git clone -q "$REPO" "$DIR"
fi
chmod +x "$DIR/wh"
mkdir -p "$BIN" "$HOME/.claude/skills" "$HOME/.config/wh/templates"
ln -sf "$DIR/wh" "$BIN/wh"
SKILL="$HOME/.claude/skills/willhaben"
if [ -d "$SKILL" ] && [ ! -L "$SKILL" ]; then
  mv "$SKILL" "$SKILL.old.$(date +%s)"
fi
ln -sfn "$DIR/skill/willhaben" "$SKILL"

# ~/.local/bin on PATH
case ":$PATH:" in
  *":$BIN:"*) ;;
  *)
    case "${SHELL:-}" in
      */zsh) RC="$HOME/.zshrc" ;;
      */bash) [ "$(uname)" = Darwin ] && RC="$HOME/.bash_profile" || RC="$HOME/.bashrc" ;;
      *) RC="$HOME/.profile" ;;
    esac
    if ! grep -qs '.local/bin' "$RC"; then
      printf '\n# wh\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$RC"
      say "Added ~/.local/bin to your PATH in $RC (new terminals pick it up)."
    fi
    export PATH="$BIN:$PATH"
    ;;
esac

# first-time config: notes folder, and name and place for message drafts
if [ ! -f "$CONF" ]; then
  name="" place="" notes="$HOME/Documents/willhaben"
  if [ -r /dev/tty ] && { : < /dev/tty; } 2>/dev/null; then
    printf 'Your first name, for message drafts (Enter to skip): '; read -r name < /dev/tty || true
    printf 'Your town or postcode, for pickups (Enter to skip): '; read -r place < /dev/tty || true
    printf 'Folder for buy/sell notes [%s]: ' "$notes"; read -r n < /dev/tty || true
    if [ -n "${n:-}" ]; then notes="${n/#\~/$HOME}"; fi
  fi
  if ! mkdir -p "$notes" 2>/dev/null; then
    say "Could not create $notes (on a Mac: no access to that folder?), using ~/.local/share/wh/notes instead."
    notes="$HOME/.local/share/wh/notes"
    mkdir -p "$notes"
  fi
  toml() { printf '"%s"' "$(printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g')"; }
  {
    echo "notes = $(toml "$notes")"
    if [ -n "$name" ]; then echo "name = $(toml "$name")"; fi
    if [ -n "$place" ]; then echo "location = $(toml "$place")"; fi
  } > "$CONF"
  say "Wrote $CONF (edit it any time)."
fi

echo
"$BIN/wh" doctor || true
echo
say "Done. wh and the willhaben skill are installed."
command -v claude >/dev/null 2>&1 || echo "Claude Code is not installed yet: https://claude.com/claude-code"
cat <<'EOF'
In Claude Code, just ask, for example:
  find me the best deal on 2x16gb ddr4
  is this a good deal: <willhaben link>
  catch up on my willhaben chats
Chats need the Claude in Chrome extension, with that Chrome logged in to willhaben.
To update later, run the same install command again.
EOF
