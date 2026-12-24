#!/bin/bash
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
if [ "$(uname -s)" != Darwin ] || [ "$(uname -m)" != arm64 ]; then
  echo '此脚本仅支持在 macOS arm64 主机上构建。' >&2; exit 1
fi
for tool in python3 npm git; do command -v "$tool" >/dev/null || { echo "缺少 $tool" >&2; exit 1; }; done
work="$(mktemp -d /private/tmp/research-agent-package.XXXXXX)"
trap 'rm -rf "$work"' EXIT
export PYINSTALLER_CONFIG_DIR="$work/pyinstaller-cache"
src="$work/source"
mkdir -p "$src/frontend" "$root/deliveries"

# Copy only the explicit runtime modules and Git-tracked frontend inputs.
for file in app.py demo_api.py demo_pipeline.py demo_free.py demo_general.py demo_images.py demo_evidence.py demo_planner.py demo_runs.py open_access.py requirements.txt; do
  cp "$root/$file" "$src/$file"
done
while IFS= read -r path; do
  mkdir -p "$src/$(dirname "$path")"
  cp "$root/$path" "$src/$path"
done < <(git -C "$root" ls-files frontend/src frontend/scripts frontend/package.json frontend/package-lock.json frontend/index.html frontend/tsconfig.json)
cp "$root/distribution/macos_entry.py" "$src/macos_entry.py"

python3 -m venv "$work/venv"
"$work/venv/bin/python" -m pip install --no-cache-dir -q -r "$src/requirements.txt" 'pyinstaller==6.16.0'
(cd "$src/frontend" && npm ci --ignore-scripts --no-audit --no-fund --cache "$work/npm-cache" && npm run build)

output="$root/deliveries/科研Agent-macOS-arm64-$(date +%Y%m%d-%H%M%S)"
mkdir "$work/dist" "$work/build"
(cd "$src" && "$work/venv/bin/pyinstaller" --noconfirm --clean --onedir --name agent-backend \
  --distpath "$work/dist" --workpath "$work/build" --specpath "$work" \
  --add-data "$src/frontend/dist:frontend/dist" \
  --collect-binaries pymupdf --collect-submodules pymupdf --copy-metadata pymupdf \
  --hidden-import demo_free --hidden-import demo_pipeline --hidden-import demo_general \
  --hidden-import demo_images --hidden-import demo_evidence --hidden-import demo_planner \
  --hidden-import demo_runs --hidden-import open_access macos_entry.py)
mkdir "$output"
cp -R "$work/dist/agent-backend" "$output/agent-backend"
cp "$root/distribution/launch_macos.command" "$output/启动科研Agent.command"
chmod 755 "$output/启动科研Agent.command"
cp "$root/distribution/README-macos.md" "$output/运行说明.md"
cp "$root/docs/科研Agent-使用说明与介绍.md" "$output/科研Agent-使用说明与介绍.md"
"$work/venv/bin/python" "$root/distribution/collect_notices.py" "$output/第三方许可" "$src/frontend"

# List every shipped file without adding a self-referential hash.
"$work/venv/bin/python" - "$output" <<'PY'
import hashlib,sys
from pathlib import Path
root=Path(sys.argv[1]);rows=[]
for p in sorted(root.rglob('*')):
    name=p.name.lower()
    if name in ('.git','__pycache__','node_modules','.venv') or name.startswith('.env') or name.endswith(('.pdf','.sqlite','.sqlite3','.db','.py','.pyc','.key')):
        raise SystemExit(f'不允许打入的文件：{p.relative_to(root)}')
    if p.is_symlink() and not p.resolve().is_relative_to(root.resolve()):
        raise SystemExit(f'包内链接指向外部：{p.relative_to(root)}')
    if p.is_file() and not p.is_symlink():
        rows.append(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(root)}')
(root/'文件清单.sha256').write_text('\n'.join(rows)+'\n',encoding='utf-8')
PY
ditto -c -k --norsrc --keepParent "$output" "$output.zip"
shasum -a 256 "$output.zip"
echo "交付目录：$output"
echo "交付 ZIP：$output.zip"
echo '构建结束；还需按运行说明核查许可、隔离数据和实际运行。'
