#!/usr/bin/env bash
set -euo pipefail

export GIT_TERMINAL_PROMPT=0

ENGINES_DIR="${ENGINES_DIR:-.engines}"
mkdir -p "${ENGINES_DIR}"

REPOS=(
  "https://github.com/alexgreensh/anidoodle"
  "https://github.com/patch-gg/pixelfx"
  "https://github.com/lemomo-ai/lemo-opuscar"
  "https://github.com/gokayfem/shader-skills"
  "https://github.com/alchaincyf/huashu-art-motion"
  "https://github.com/Vincentwei1021/video-shotcraft"
  "https://github.com/heygen-com/hyperframes"
  "https://github.com/heygen-com/hyperframes-community-skills"
  "https://github.com/mattypark/Motion-graphics-skill"
  "https://github.com/bestagentkits/motion-video-skill"
  "https://github.com/bangtutorial/bang-motion"
  "https://github.com/artemnovitckii/claude-animation-skills"
  "https://github.com/krisuuu2/code-animation-skill"
)

ready_count=0
skipped_count=0

clone_with_retry() {
  local url="$1"
  local dest="$2"
  local attempt=1
  while [[ "${attempt}" -le 2 ]]; do
    if git clone --depth 1 --single-branch "${url}" "${dest}" >/dev/null 2>&1; then
      return 0
    fi
    rm -rf "${dest}"
    attempt=$((attempt + 1))
    sleep 2
  done
  return 1
}

for repo_url in "${REPOS[@]}"; do
  repo_name="$(basename "${repo_url}" .git)"
  dest="${ENGINES_DIR}/${repo_name}"

  if [[ -d "${dest}/.git" ]]; then
    if git -C "${dest}" pull --ff-only >/dev/null 2>&1; then
      ready_count=$((ready_count + 1))
    else
      ready_count=$((ready_count + 1))
    fi
  else
    rm -rf "${dest}"
    if clone_with_retry "${repo_url}" "${dest}"; then
      ready_count=$((ready_count + 1))
    else
      skipped_count=$((skipped_count + 1))
    fi
  fi
done

echo "engines_synced=${ready_count} engines_skipped=${skipped_count}"

if command -v python3 >/dev/null 2>&1; then
  python3 -m playwright install chromium >/dev/null 2>&1
  echo "chromium_ready"
else
  echo "error:python3_missing" >&2
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  echo "error:ffmpeg_missing" >&2
  exit 1
fi

echo "setup_complete"
