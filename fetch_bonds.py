"""한국·미국·독일 국채 10년물 일별 금리와 원/달러·원/유로 매매기준율(서울외국환중개)을
받아 data/bond.json 으로 저장 (GitHub Actions에서 매일 실행).
공개 데이터만 다룹니다. 이 저장소에는 다른 데이터(Costar·RCA 등)를 절대 넣지 마세요."""
import csv, io, json, os, re, sys, urllib.request, datetime as dt

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'bond.json')
KEY = os.environ.get('ECOS_KEY', '').strip()
DAYS = 60
today = dt.date.today()
start = today - dt.timedelta(days=DAYS)
UA = {'User-Agent': 'Mozilla/5.0 (sra-bond-fetch)', 'Cache-Control': 'no-cache', 'Pragma': 'no-cache'}

def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode('utf-8', 'replace')

def csv_rows(text):
    out = []
    for line in text.splitlines():
        m = re.match(r'^"?(\d{4}-\d{2}-\d{2})"?[;,]\s*"?(-?\d+(?:[.,]\d+)?)"?', line)
        if m:
            out.append([m.group(1), float(m.group(2).replace(',', '.'))])
    return out

def ecos(stat, item):
    if not KEY:
        raise RuntimeError('ECOS_KEY 비밀값이 설정되지 않음')
    u = (f'https://ecos.bok.or.kr/api/StatisticSearch/{KEY}/json/kr/1/1000/{stat}/D/'
         f'{start:%Y%m%d}/{today:%Y%m%d}/{item}')
    j = json.loads(get(u))
    if 'StatisticSearch' not in j:
        raise RuntimeError('ECOS 응답: ' + json.dumps(j.get('RESULT', j), ensure_ascii=False))
    out = []
    for r in j['StatisticSearch']['row']:
        t = str(r['TIME'])
        try:
            out.append([f'{t[:4]}-{t[4:6]}-{t[6:8]}', float(str(r['DATA_VALUE']).replace(',', ''))])
        except (TypeError, ValueError):
            pass
    return out

def kr():  return ecos('817Y002', '010210000')   # 시장금리(일별) 국고채 10년
def smbs(ccy):
    # 서울외국환중개 매매기준율 (엑셀 백데이터 Power Query와 같은 출처)
    t = get(f'http://www.smbs.biz/ExRate/StdExRate_xml.jsp?arr_value={ccy}_{start:%Y-%m-%d}_{today:%Y-%m-%d}')
    out = []
    for yy, mm, dd, v in re.findall(r"label='(\d{2})\.(\d{2})\.(\d{2})'[^>]*?value='([\d.,]+)'", t):
        out.append([f'20{yy}-{mm}-{dd}', float(v.replace(',', ''))])
    if not out:
        raise RuntimeError('서울외국환중개 응답 형식 오류')
    return out

def usd():
    try: return smbs('USD')
    except Exception: return ecos('731Y001', '0000001')   # 예비: 한국은행 ECOS 원/달러 매매기준율
def eur():
    try: return smbs('EUR')
    except Exception: return ecos('731Y001', '0000003')   # 예비: 한국은행 ECOS 원/유로 매매기준율

TR_BASE = 'https://home.treasury.gov/resource-center/data-chart-center/interest-rates/'

def treasury_parse_csv(t):
    rows = list(csv.reader(io.StringIO(t)))
    if not rows:
        return []
    head = [h.strip().strip('"').lower() for h in rows[0]]
    if '10 yr' not in head:
        raise RuntimeError('재무부 응답 형식 오류 (10 Yr 열 없음)')
    i = head.index('10 yr')
    out = []
    for r in rows[1:]:
        if len(r) <= i:
            continue
        m = re.match(r'^(\d{2})/(\d{2})/(\d{4})$', r[0].strip())
        try:
            v = float(r[i])
        except ValueError:
            continue
        if m:
            out.append([f'{m.group(3)}-{m.group(1)}-{m.group(2)}', v])
    return out

def treasury_parse_xml(t):
    out = []
    for blk in re.findall(r'<m:properties>(.*?)</m:properties>', t, re.S):
        d = re.search(r'<d:NEW_DATE[^>]*>(\d{4}-\d{2}-\d{2})', blk)
        v = re.search(r'<d:BC_10YEAR[^>]*>(-?\d+(?:\.\d+)?)<', blk)
        if d and v:
            out.append([d.group(1), float(v.group(1))])
    return out

def treasury_all():
    # 재무부 10년 CMT를 세 경로로 받아 합침 (연간 CSV는 사이트 캐시 때문에 최근 며칠이 늦게 바뀌는 경우가 있음)
    ts = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d%H%M')
    months = sorted({f'{today:%Y%m}', f'{(today.replace(day=1) - dt.timedelta(days=1)):%Y%m}'})
    srcs = []
    for ym in months:
        srcs.append((f'월별 XML {ym}', lambda ym=ym: treasury_parse_xml(get(
            f'{TR_BASE}pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value_month={ym}&_={ts}'))))
        srcs.append((f'월별 CSV {ym}', lambda ym=ym: treasury_parse_csv(get(
            f'{TR_BASE}daily-treasury-rates.csv/all/{ym}?type=daily_treasury_yield_curve'
            f'&field_tdr_date_value_month={ym}&page&_format=csv&_={ts}'))))
    for y in range(start.year, today.year + 1):
        srcs.append((f'연간 CSV {y}', lambda y=y: treasury_parse_csv(get(
            f'{TR_BASE}daily-treasury-rates.csv/{y}/all?type=daily_treasury_yield_curve'
            f'&field_tdr_date_value={y}&page&_format=csv&_={ts}'))))
    m, fails = {}, []
    for name, fn in srcs:
        try:
            rows = sorted(fn())
            print('  재무부', name, '->', rows[-1] if rows else '값 없음')
            for d, v in rows:
                m[d] = v
        except Exception as e:
            print('  재무부', name, '-> 실패', e)
            fails.append(name)
    if not m:
        raise RuntimeError('모든 경로 실패' if fails else '값 없음')
    return sorted([d, m[d]] for d in m)

WARN = []   # 받기는 됐지만 확인이 필요한 사항 (bond.json 의 err 에 함께 기록)

def us():
    # 재무부(당일 저녁 게시)와 FRED(1~2영업일 늦게 게시)를 둘 다 받아 합침 → 어느 한쪽이 막혀도 빠른 쪽 값이 반영됨
    # 같은 날짜는 재무부 값을 우선 (두 출처는 같은 10년 CMT 시리즈)
    m, notes = {}, []
    try:
        fr = csv_rows(get(f'https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10&cosd={start:%Y-%m-%d}'))
        print('  FRED DGS10 ->', fr[-1] if fr else '값 없음')
        for d, v in fr:
            if d >= f'{start:%Y-%m-%d}':
                m[d] = v
    except Exception as e:
        notes.append(f'FRED 실패({e})')
    try:
        tr = [r for r in treasury_all() if r[0] >= f'{start:%Y-%m-%d}']
        if not tr:
            raise RuntimeError('값 없음')
        for d, v in tr:
            m[d] = v
    except Exception as e:
        notes.append(f'재무부 실패({e})')
    if not m:
        raise RuntimeError(' · '.join(notes) or '받은 값이 없음')
    if notes:
        WARN.append('us: ' + ' · '.join(notes) + ' → 다른 출처 값으로 반영')
    return sorted([d, m[d]] for d in m)

def de():
    # 독일 연방은행: 10년 지표물(현재 발행된 10년 만기 연방채) 수익률 — Bloomberg 독일 10년물과 같은 기준
    # 전체 구간을 매번 통째로 받아 교체 (과거 값도 같은 시리즈로 통일)
    return csv_rows(get('https://api.statistiken.bundesbank.de/rest/data/BBSSY/'
                        'D.REN.EUR.A630.000000WT1010.A?format=csv&lang=en&startPeriod=1999-01-01'))

def main():
    old = {}
    if os.path.exists(OUT):
        try:
            old = json.load(open(OUT, encoding='utf-8'))
        except Exception:
            old = {}
    res, err = {}, []
    for k, f in (('kr', kr), ('us', us), ('de', de), ('usd', usd), ('eur', eur)):
        try:
            rows = f()
            if not rows:
                raise RuntimeError('받은 값이 없음')
            res[k] = rows
        except Exception as e:
            err.append(f'{k}: {e}')
    data = {'t': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), 'err': err + WARN}
    # 독일은 전체 구간 보관 (받기 실패 시 직전 파일이 같은 시리즈일 때만 유지)
    if 'de' in res and len(res['de']) > 1000:
        data['de'] = sorted(res['de']); data['deSrc'] = 'WT1010'
    elif old.get('deSrc') == 'WT1010':
        data['de'] = old.get('de', []); data['deSrc'] = 'WT1010'
    for k in ('kr', 'us', 'de', 'usd', 'eur'):
        if k == 'de' and 'deSrc' in data:
            continue
        m = {d: v for d, v in old.get(k, [])}
        m.update({d: v for d, v in res.get(k, [])})
        data[k] = [[d, m[d]] for d in sorted(m)][-400:]      # 최근 400개 영업일만 보관
    # 수동 입력값 (manual_bonds.json) — 공식 사이트에는 올라왔는데 자동 수집이 늦을 때 직접 넣는 값. 받아온 값보다 우선
    MAN = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'manual_bonds.json')
    if os.path.exists(MAN):
        try:
            man = json.load(open(MAN, encoding='utf-8'))
            for k in ('kr', 'us', 'de', 'usd', 'eur'):
                rows = [r for r in man.get(k, []) if isinstance(r, list) and len(r) == 2 and r[1] is not None]
                if not rows:
                    continue
                m = {d: v for d, v in data.get(k, [])}
                for d, v in rows:
                    print('  수동 입력', k, d, v, '(자동 수집 값:', m.get(d), ')')
                    m[d] = float(v)
                data[k] = [[d, m[d]] for d in sorted(m)]
        except Exception as e:
            data['err'].append(f'manual_bonds.json 읽기 실패: {e}')
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as fp:
        json.dump(data, fp, ensure_ascii=False, separators=(',', ':'))
    for k in ('kr', 'us', 'de', 'usd', 'eur'):
        last = data[k][-1] if data[k] else None
        print(k, 'OK' if k in res else 'FAIL', last)
    for e in err:
        print('ERROR', e)
    if len(err) == 5:
        sys.exit(1)

if __name__ == '__main__':
    main()
