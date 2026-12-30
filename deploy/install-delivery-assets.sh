#!/usr/bin/env bash
# Stage only the reviewed runtime files. Do not change user configuration, install
# any package, modify the systemd search path or start background processes here.
set -euo pipefail
if [[ $# != 1 || ${1:-} != /* || $1 == / || $1 == */../* || $1 == */.. ]]; then
  echo '请传入独立的运行目录绝对路径。' >&2
  exit 2
fi
source_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
target_dir="$1/deploy"
assets=(web-acceptance/{run-case.cjs,ai-usage.cjs,midscene-web-acceptance.service,20-nps.conf,sites.example.json,README.md}
        web-acceptance/{nps-qa.py,nps-workbench.cjs,nps.cjs,nps-evidence.cjs,nps-page.cjs,nps-dashboard.cjs}
        visual-regression/{midscene-visual-regression.service,midscene-visual-regression.timer,README.md})
for item in "${assets[@]}"; do
  [[ -s "$source_dir/$item" ]] || { echo "缺少发布文件 $item" >&2; exit 1; }
done
install -d -m 0755 "$target_dir/web-acceptance" "$target_dir/visual-regression"
for item in "${assets[@]}"; do
  install -m 0644 "$source_dir/$item" "$target_dir/$item"
done
