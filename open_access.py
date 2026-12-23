"""Retrieve a PMC Open Access PDF only after checking its article identity."""
import json
import re
import urllib.error
import urllib.parse
import urllib.request


class OpenAccessUnavailable(Exception):
    def __init__(self, message, reason='transient'):
        super().__init__(message)
        self.reason = reason


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _fetch(url, limit, timeout=20):
    opener = urllib.request.build_opener(NoRedirect())
    req = urllib.request.Request(url, headers={'User-Agent': 'NBResearchAssistant/1.0', 'Accept': 'application/json,application/pdf'})
    with opener.open(req, timeout=timeout) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise OpenAccessUnavailable('开放全文超过 20 MB，请手动上传。','not_available')
    return data


def fetch_open_pdf(pmid, timeout=20):
    if not isinstance(pmid, str) or not re.fullmatch(r'[0-9]{1,12}', pmid):
        raise OpenAccessUnavailable('无效的论文编号。')
    try:
        params = urllib.parse.urlencode({'ids': pmid, 'idtype': 'pmid', 'format': 'json', 'versions': 'yes', 'tool': 'nb_research_assistant'})
        data = json.loads(_fetch('https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/?' + params, 1024 * 1024, timeout))
        records = data.get('records', [])
        if not records or (len(records)==1 and records[0].get('status')=='error'):
            raise OpenAccessUnavailable('未找到开放全文，请上传 PDF。','not_available')
        if len(records) != 1 or str(records[0].get('pmid')) != pmid:
            raise OpenAccessUnavailable('开放全文身份无法确认，请上传 PDF。','identity_unconfirmed')
        versions = [item.get('pmcid') for item in records[0].get('versions', []) if item.get('current') is True]
        if len(versions) != 1 or not isinstance(versions[0], str) or not re.fullmatch(r'PMC[0-9]+\.[0-9]+', versions[0]):
            raise OpenAccessUnavailable('未找到可用的开放全文版本，请上传 PDF。','not_available')
        version = versions[0]
        root = 'https://pmc-oa-opendata.s3.amazonaws.com/' + version + '/'
        meta = json.loads(_fetch(root + version + '.json', 1024 * 1024, timeout))
        if str(meta.get('pmid')) != pmid or meta.get('pmcid') != version.split('.')[0] or str(meta.get('version')) != version.split('.')[1] or meta.get('is_pmc_openaccess') is not True:
            raise OpenAccessUnavailable('开放全文身份或授权状态无法确认，请上传 PDF。','identity_unconfirmed')
        pdf = meta.get('pdf_url')
        parsed = urllib.parse.urlsplit(pdf if isinstance(pdf, str) else '')
        if parsed.scheme != 's3' or parsed.netloc != 'pmc-oa-opendata' or parsed.path != '/' + version + '/' + version + '.pdf':
            raise OpenAccessUnavailable('该论文没有可用的开放 PDF，请上传 PDF。','not_available')
        raw = _fetch(root + version + '.pdf', 20 * 1024 * 1024, timeout)
        if not raw.startswith(b'%PDF-'):
            raise OpenAccessUnavailable('开放全文不是有效 PDF，请上传 PDF。','identity_unconfirmed')
        return raw, version
    except OpenAccessUnavailable:
        raise
    except urllib.error.HTTPError as exc:
        if exc.code==404:raise OpenAccessUnavailable('该论文没有可用的开放 PDF，请上传 PDF。','not_available') from exc
        raise OpenAccessUnavailable('暂时无法获取开放全文，请检查网络或上传 PDF。','transient') from exc
    except Exception as exc:
        raise OpenAccessUnavailable('暂时无法获取开放全文，请检查网络或上传 PDF。') from exc
