#!/bin/sh
# One-line source installer for Linux and macOS:
#   curl -fsSL https://raw.githubusercontent.com/EroPerez/VoxBridge-AI/main/scripts/install.sh | sh
# Fetches the source and hands over to the platform installer. Windows: install.ps1.
set -eu

die() { echo "VoxBridge installer: $*" >&2; exit 1; }

usage() {
    cat <<'HELP'
Usage: install.sh [--dir PATH] [--ref BRANCH|TAG|SHA] [platform installer options]
--dir PATH   Source checkout (default: $VOXBRIDGE_DIR or ~/VoxBridge-AI).
--ref REF    Version to install (default: $VOXBRIDGE_REF or main).
Other options go to install-linux.sh / install-macos.sh, for example
--system-deps --models. Piped usage: curl ... | sh -s -- --system-deps --models
Rerun to update. Local changes to tracked files are never overwritten.
HELP
}

# Everything runs from main so a truncated download executes nothing.
main() {
    dir=${VOXBRIDGE_DIR:-${HOME:?HOME is not set}/VoxBridge-AI}
    ref=${VOXBRIDGE_REF:-main}
    repo=${VOXBRIDGE_REPO:-https://github.com/EroPerez/VoxBridge-AI.git}
    system_deps=0

    # Rotate through the arguments, keeping those meant for the platform installer.
    count=$#
    while [ "$count" -gt 0 ]; do
        arg=$1
        shift
        count=$((count - 1))
        case "$arg" in
            -h|--help) usage; return 0 ;;
            --dir|--ref)
                [ "$count" -gt 0 ] || die "$arg needs a value"
                if [ "$arg" = --dir ]; then dir=$1; else ref=$1; fi
                shift
                count=$((count - 1))
                ;;
            *)
                [ "$arg" != --system-deps ] || system_deps=1
                set -- "$@" "$arg"
                ;;
        esac
    done

    case "$(uname -s)" in
        Linux) platform=linux ;;
        Darwin) platform=macos ;;
        MINGW*|MSYS*|CYGWIN*) die "on Windows use PowerShell with scripts/install.ps1" ;;
        *) die "unsupported operating system: $(uname -s)" ;;
    esac
    [ "$(id -u)" -ne 0 ] || die "run as your regular user, not root"
    case "$ref" in -*) die "invalid ref: $ref" ;; esac

    if ! command -v git >/dev/null 2>&1; then
        if [ "$platform" = linux ] && [ "$system_deps" = 1 ] && command -v apt-get >/dev/null 2>&1; then
            sudo apt-get update && sudo apt-get install -y git
        elif [ "$platform" = linux ] && [ "$system_deps" = 1 ] && command -v dnf >/dev/null 2>&1; then
            sudo dnf install -y git
        else
            die "install git first"
        fi
    fi

    if [ -e "$dir/.git" ]; then
        [ "$(git -C "$dir" config --get remote.origin.url)" = "$repo" ] ||
            die "$dir is a checkout of another repository"
        changes=$(git -C "$dir" status --porcelain --untracked-files=no) || die "cannot inspect $dir"
        [ -z "$changes" ] || die "$dir has local changes; commit or stash them, or use --dir"
    else
        if [ -e "$dir" ]; then
            [ -d "$dir" ] && [ -z "$(ls -A "$dir")" ] || die "$dir exists and is not an empty directory"
        fi
        git init -q "$dir"
        git -C "$dir" remote add origin "$repo"
    fi

    echo "Fetching $ref into $dir"
    git -C "$dir" fetch -q --depth 1 origin "$ref" ||
        die "cannot fetch $ref (a private repository needs git credentials, e.g. gh auth setup-git)"
    git -C "$dir" checkout -q --detach FETCH_HEAD

    # stdin is the script itself when piped; keep child processes away from it.
    sh "$dir/scripts/install-$platform.sh" "$@" </dev/null
}

main "$@"
