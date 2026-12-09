#!/usr/bin/env bash
# check-public.sh: nothing private or vendor-owned in the kit before a commit
# or a push (the kit is public).
#
#   tools/check-public.sh            the files git would commit (tracked and
#                                    staged), from the kit's root
#   tools/check-public.sh --all      every file in the tree (untracked too)
#   tools/check-public.sh FILE...    these files
#
# As a git hook: ln -s ../../tools/check-public.sh .git/hooks/pre-commit
#
# Flags (exit 1):
#   - private IPv4 addresses (10/8, 172.16/12, 192.168/16) and link-local
#     ones; examples use <printer-ip> or the documentation ranges 192.0.2.x,
#     198.51.100.x, 203.0.113.x. The address lists Kiln OS itself ships in
#     example configs are written as CIDR ranges (".0/8", ".0/16"): allowed
#   - tokens and keys: GitHub (ghp_, gho_, github_pat_), GitLab (glpat-),
#     Slack (xox), AWS (AKIA), private key blocks, "token = <hex>" lines
#   - e-mail addresses other than noreply ones
#   - vendor files by name or content: MCU data dictionaries (*.dict,
#     *.dict.json), firmware and images (*.bin, *.hex, *.img, *.swu, *.tgz,
#     *.squashfs, xImage*, uImage*), stock update packages
#   - binary files over 1 MB
#   - every fixed string in the local, never committed pattern file
#     ${KILN_PRIVATE_PATTERNS:-~/.config/kiln-dev/private-patterns} (one per
#     line, # comments, matched case-sensitively): host names, your own addresses, server URLs, the
#     stock update password. Missing file: a warning, the generic checks run.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 2
PATTERNS=${KILN_PRIVATE_PATTERNS:-$HOME/.config/kiln-dev/private-patterns}

if [ "${1:-}" = --all ]; then
	mapfile -t files < <(find . \( -path ./.git -o -name __pycache__ \) -prune -o -type f -print | sed 's|^\./||')
elif [ $# -gt 0 ]; then
	files=("$@")
else
	mapfile -t files < <( { git ls-files; git diff --cached --name-only --diff-filter=ACMR; } | sort -u)
fi

bad=0
flag() { echo "check-public: $1: $2"; bad=$((bad + 1)); }

# This script names the patterns it looks for; it is checked by name only
self=tools/check-public.sh

for f in "${files[@]}"; do
	[ -f "$f" ] || continue
	case $f in
	*.dict|*.dict.json|*.bin|*.hex|*.img|*.swu|*.tgz|*.squashfs|*/xImage*|*/uImage*|xImage*|uImage*)
		flag "$f" "vendor or firmware file type"; continue ;;
	esac
	size=$(wc -c < "$f")
	if ! grep -Iq . "$f" 2>/dev/null && [ "$size" -gt 0 ]; then
		[ "$size" -gt 1048576 ] && flag "$f" "binary file over 1 MB"
		continue
	fi
	[ "$f" = "$self" ] && continue
	# private and link-local IPv4 (not CIDR network lines like 10.0.0.0/8)
	grep -nEo '(^|[^0-9.])(10\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}|172\.(1[6-9]|2[0-9]|3[01])\.[0-9]{1,3}\.[0-9]{1,3}|192\.168\.[0-9]{1,3}\.[0-9]{1,3}|169\.254\.[0-9]{1,3}\.[0-9]{1,3})(/[0-9]+)?' "$f" |
		grep -vE '\.0/[0-9]+$' | while IFS= read -r m; do
			echo "check-public: $f:${m%%:*}: private address ${m#*:}"
		done | grep . && bad=$((bad + 1))
	grep -nE 'gh[po]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{16,}|xox[abp]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|token[ _]*[:=][ "'"'"']*[0-9a-f]{32,}' "$f" |
		sed "s|^|check-public: $f: token or key: |" | grep . && bad=$((bad + 1))
	grep -noE '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}' "$f" |
		grep -viE 'noreply|@example\.(com|org)|@localhost' |
		sed "s|^|check-public: $f: e-mail address: |" | grep . && bad=$((bad + 1))
	grep -qaE 'Data Dictionary|"commands": *\{.*"identify' "$f" 2>/dev/null &&
		grep -qaE '"build_versions"' "$f" && flag "$f" "an MCU data dictionary"
done

if [ -f "$PATTERNS" ]; then
	n=0
	while IFS= read -r p || [ -n "$p" ]; do
		n=$((n + 1))
		case $p in ''|'#'*) continue ;; esac
		for f in "${files[@]}"; do
			[ -f "$f" ] || continue
			if grep -qF -- "$p" "$f"; then
				# the pattern itself is never printed
				flag "$f" "matches line $n of $PATTERNS"
			fi
		done
	done < "$PATTERNS"
else
	echo "check-public: warning: no $PATTERNS (your host names, addresses, server URLs,"
	echo "  the stock update password, one per line): only the generic checks ran"
fi

if [ $bad -gt 0 ]; then
	echo "check-public: $bad finding(s); nothing private or vendor-owned may go into the kit"
	exit 1
fi
echo "check-public: clean (${#files[@]} files)"
