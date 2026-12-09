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

# Python 3.11+ (macOS ships 3.9, which is too old)
py_ok() { command -v "$1" >/dev/null 2>&1 && "$1" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; }
if ! py_ok python3; then
  if command -v brew >/dev/null 2>&1; then
    say "Installing a current Python with Homebrew (your python3 is older than 3.11) ..."
    brew install python
    hash -r
  fi
  py_ok python3 || die "wh needs Python 3.11 or newer as python3. Install it (brew install python, or python.org), open a new terminal and run this command again."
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
    [ -n "${n:-}" ] && notes="${n/#\~/$HOME}"
  fi
  mkdir -p "$notes"
  toml() { printf '"%s"' "$(printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g')"; }
  {
    echo "notes = $(toml "$notes")"
    [ -n "$name" ] && echo "name = $(toml "$name")"
    [ -n "$place" ] && echo "location = $(toml "$place")"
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
