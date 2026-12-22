"""Load explicitly sourced, local pre-stored cases; never perform prediction."""
import json
import hashlib
import re
from pathlib import Path
from urllib.parse import urlsplit

NOTICE = '预存案例，未执行实时预测'


def _safe_url(value):
    if not isinstance(value, str):
        return False
    parsed = urlsplit(value)
    return parsed.scheme == 'https' and bool(parsed.hostname) and not parsed.username and not parsed.password


def _clean(value):
    return ' '.join(value.split()).casefold() if isinstance(value, str) else ''


def load_case_sets(root: Path, allow_synthetic=False):
    """Invalid or unsourced files are not available to the workflow."""
    result = {}
    conflicts = set()
    if not root.is_dir():
        return result
    for path in root.glob('*.json'):
        try:
            if path.is_symlink() or path.stat().st_size > 1024 * 1024:
                continue
            data = json.loads(path.read_text(encoding='utf-8'))
            case_id = data.get('id')
            if not isinstance(case_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', case_id):
                continue
            if type(data.get('schema_version')) is not int or data['schema_version'] != 2 or type(data.get('synthetic')) is not bool:
                continue
            if data['synthetic'] and not allow_synthetic:
                continue
            if not isinstance(data.get('title'), str) or not data['title'].strip() or not _safe_url(data.get('source_url')):
                continue
            cases = data.get('cases')
            if not isinstance(cases, list) or not cases:
                continue
            valid = True
            ids = set()
            for case in cases:
                if not isinstance(case, dict) or not all(isinstance(case.get(k), str) and case[k].strip() for k in ('id', 'compound', 'target', 'condition', 'applicability', 'description')):
                    valid = False
                    break
                if not isinstance(case.get('compound_aliases'), list) or not all(isinstance(alias, str) and alias.strip() for alias in case['compound_aliases']):
                    valid = False
                    break
                if not _safe_url(case.get('source_url')) or not isinstance(case.get('pmids'), list) or not case['pmids'] or not all(isinstance(p, str) and p.isdigit() for p in case['pmids']):
                    valid = False
                    break
                if case['id'] in ids:
                    valid = False
                    break
                ids.add(case['id'])
            if valid:
                if case_id in result or case_id in conflicts:
                    result.pop(case_id, None)
                    conflicts.add(case_id)
                else:
                    result[case_id] = data
        except (OSError, UnicodeError, ValueError, TypeError, AttributeError):
            continue
    return result


def load_approved_case_sets(root: Path):
    """Only load sets whose exact bytes are pinned in the local manifest."""
    try:
        manifest_path = root / 'manifest.json'
        if manifest_path.is_symlink() or manifest_path.stat().st_size > 65536:
            return {}
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        if type(manifest.get('schema_version')) is not int or manifest['schema_version'] != 1 or not isinstance(manifest.get('approved'), dict):
            return {}
        loaded = load_case_sets(root)
        result = {}
        for case_id, expected in manifest['approved'].items():
            if not isinstance(case_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', case_id):
                continue
            path = root / (case_id + '.json')
            if not isinstance(expected, str) or not re.fullmatch(r'[a-f0-9]{64}', expected) or path.is_symlink() or case_id not in loaded:
                continue
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != expected or json.loads(raw) != loaded[case_id]:
                continue
            result[case_id] = {**loaded[case_id], 'version_sha256': expected}
        return result
    except (OSError, UnicodeError, ValueError, TypeError, AttributeError):
        return {}


def compare_case(case_set, compound, condition, pmid=None, target=None):
    if not all(isinstance(value, str) and value.strip() for value in (compound, condition)):
        return {'status': 'needs_input', 'reason': '请明确化合物及疾病或表型。', 'notice': NOTICE}
    if pmid is not None and (not isinstance(pmid, str) or not pmid.isdigit()):
        return {'status': 'needs_input', 'reason': '请提供有效 PMID。', 'notice': NOTICE}
    if target is not None and (not isinstance(target, str) or not target.strip()):
        return {'status': 'needs_input', 'reason': '请明确靶点或留空。', 'notice': NOTICE}
    matches = []
    for item in case_set['cases']:
        names = [item['compound'], *item['compound_aliases']]
        if (_clean(compound) in {_clean(name) for name in names} and _clean(item['condition']) == _clean(condition)
                and (target is None or _clean(item['target']) == _clean(target))
                and (pmid is None or pmid in item['pmids'])):
            matches.append({'id': item['id'], 'compound': item['compound'], 'target': item['target'],
                            'condition': item['condition'], 'pmids': item['pmids'], 'applicability': item['applicability'],
                            'description': item['description'], 'source_url': item['source_url']})
    if pmid is None and len(matches) > 1:
        return {'status': 'needs_input', 'reason': '匹配多个预存案例，请指定 PMID。', 'notice': NOTICE}
    return {'status': 'success', 'match_status': 'matched' if matches else 'no_match',
            'notice': NOTICE, 'case_set_id': case_set['id'], 'case_set_title': case_set['title'],
            'case_set_source_url': case_set['source_url'], 'case_set_version': case_set.get('version_sha256'),
            'matches': matches}
