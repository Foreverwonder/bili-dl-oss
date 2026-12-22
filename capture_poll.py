"""自动续码抓包：二维码过期自动重生成，最多三轮；确认瞬间把原始响应落盘。"""
import json, time, httpx, qrcode

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36'
GEN = 'https://passport.bilibili.com/x/passport-login/web/qrcode/generate'
POLL = 'https://passport.bilibili.com/x/passport-login/web/qrcode/poll'
client = httpx.Client(headers={'User-Agent': UA})

for round_no in range(1, 4):
    data = client.get(GEN, timeout=10).json()['data']
    json.dump({'url': data['url'], 'key': data['qrcode_key']}, open('qr_session.json', 'w'))
    qrcode.make(data['url'], border=2).save('qr_login.png')
    print(f'[{time.strftime("%H:%M:%S")}] 第{round_no}轮二维码已生成', flush=True)
    deadline = time.time() + 175
    last_code = None
    while time.time() < deadline:
        r = client.get(POLL, params={'qrcode_key': data['qrcode_key']}, follow_redirects=False)
        try:
            inner = r.json().get('data') or {}
            code = inner.get('code')
        except Exception:
            code = f'non-json:{r.status_code}'
        if code != last_code:
            print(f'[{time.strftime("%H:%M:%S")}] code={code} status={r.status_code}', flush=True)
            last_code = code
        if code == 0:
            capture = {
                'status_code': r.status_code,
                'headers': list(r.headers.multi_items()),
                'body': r.text,
                'cookie_jar': [f'{c.name}={c.value}' for c in client.cookies.jar],
            }
            open('qr_capture.json', 'w', encoding='utf-8').write(json.dumps(capture, ensure_ascii=False, indent=1))
            print('CAPTURED -> qr_capture.json', flush=True)
            raise SystemExit(0)
        if code == 86038:
            break
        time.sleep(1.5)
print('TIMEOUT：三轮全部过期', flush=True)
