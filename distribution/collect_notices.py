"""Collect dependency license notices from an isolated build environment."""
import json
import hashlib
import re
import shutil
import sys
from importlib import metadata
from pathlib import Path


def safe(value):
    return re.sub(r'[^A-Za-z0-9_.-]+','_',value)[:120]


def copy_notice(source, folder):
    if source.is_file() and source.stat().st_size <= 2_000_000:
        folder.mkdir(parents=True,exist_ok=True)
        destination=folder/source.name
        if not destination.exists():shutil.copyfile(source,destination)
        return True
    return False


def main():
    output=Path(sys.argv[1]);frontend=Path(sys.argv[2]);output.mkdir(parents=True,exist_ok=True)
    rows=['# 构建依赖许可证清单','',
          '该清单包含隔离构建环境中的 Python 包及 npm 锁文件包，可能多于实际运行依赖。',
          '缺少本地许可文本的条目需按包名和版本向上游核对。','',
          'PyMuPDF 采用 AGPL-3.0 或 Artifex 商业授权；分发时的适用条件及源码提供义务需要核实。','']
    rows.append('## Python 包\n')
    for dist in sorted(metadata.distributions(),key=lambda d:(d.metadata.get('Name') or '').lower()):
        name=dist.metadata.get('Name') or 'unknown';version=dist.version
        license_text=dist.metadata.get('License-Expression') or dist.metadata.get('License') or '查看许可证文件或上游元数据'
        license_text=' '.join(license_text.split())[:180]
        folder=output/'python'/safe(name+'-'+version);found=False
        for entry in dist.files or []:
            path=str(entry);base=Path(path).name.upper()
            if '.dist-info/' in path and (base.startswith(('LICENSE','COPYING','NOTICE'))):
                found=copy_notice(Path(dist.locate_file(entry)),folder) or found
        rows.append(f'- {name} {version}：{license_text}；本地许可文件：{"有" if found else "未发现"}')
    rows.append('\n## npm 锁文件包\n')
    lock=json.loads((frontend/'package-lock.json').read_text(encoding='utf-8'))
    for relative,entry in sorted(lock.get('packages',{}).items()):
        if not relative.startswith('node_modules/') or not isinstance(entry,dict):continue
        path=(frontend/relative).resolve()
        if not path.is_relative_to((frontend/'node_modules').resolve()):continue
        name=entry.get('name') or relative.rsplit('node_modules/',1)[-1]
        version=entry.get('version','unknown');folder=output/'npm'/safe(name+'-'+version);found=False
        if not path.is_dir():
            rows.append(f'- {name} {version}：{entry.get("license","查看上游元数据")}；本机隔离构建未安装（可能为其他平台可选依赖）')
            continue
        package=path/'package.json'
        if package.is_file() and json.loads(package.read_text(encoding='utf-8')).get('version')!=version:
            raise ValueError(f'npm lock mismatch: {name}')
        for item in path.iterdir():
            if item.name.upper().startswith(('LICENSE','LICENCE','COPYING','NOTICE')):
                found=copy_notice(item,folder) or found
        note=''
        if not found and name=='@ant-design/icons-svg' and version=='4.6.0':
            # The npm tarball omits its license. The sibling package's MIT
            # text equals the upstream repository LICENSE at the npm gitHead.
            sibling=frontend/'node_modules/@ant-design/icons/LICENSE'
            expected='5d367fb0a07340571542eb4ee8eb1add62d37b71bad6786a57c2e9a86bf76c70'
            if sibling.is_file() and hashlib.sha256(sibling.read_bytes()).hexdigest()==expected:
                found=copy_notice(sibling,folder)
                note='；来源：ant-design-icons 仓库提交 7f2516ac91226d2b41f93b35cb5197c8d94f7189 的 LICENSE'
        if not found and name=='toggle-selection' and version=='1.0.6':
            upstream=Path(__file__).resolve().parent/'upstream-licenses'/'toggle-selection-LICENSE'
            expected='771e50e27b24269923639e8e0cc650e7187ffeab5726f6a6f47d9ea83865089d'
            if upstream.is_file() and hashlib.sha256(upstream.read_bytes()).hexdigest()==expected:
                found=copy_notice(upstream,folder)
                note='；补充上游 gh-pages 提交 888650b271ee4937e2baff6a43bee744635601e3 的许可文本；该版本原发布提交缺失许可文件，适用性仍需核实'
        rows.append(f'- {name} {version}：{entry.get("license","查看上游元数据")}；本地许可文件：{"有" if found else "未发现"}{note}')
    (output/'依赖许可证清单.md').write_text('\n'.join(rows)+'\n',encoding='utf-8')


if __name__=='__main__':main()
