import os, re, json, math
from datetime import datetime, timezone, timedelta
from pathlib import Path
import requests
from playwright.sync_api import sync_playwright

SOURCE = 'https://poestash.pages.dev/#poe2/campaign'
STATE = Path('state.json')
DEFAULT_ROLE_ID = '1584800314609893496'
DEFAULT_BANNER_URL = 'https://cdn.cloudflare.steamstatic.com/steam/apps/2694490/header.jpg'

def prediction():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(SOURCE, wait_until='domcontentloaded', timeout=60000)
        page.wait_for_timeout(10000)
        body = page.locator('body').inner_text()
        browser.close()
    # Only inspect the stash timer section, not the league countdown.
    section = re.split(r'PoE Stash Tab Sale Timer', body, flags=re.I)[-1]
    section = re.split(r'Recent Confirmed Sales', section, flags=re.I)[0]
    match = re.search(r'(\d+)\s*Days?\s*:?\s*(\d+)\s*Hours?\s*:?\s*(\d+)\s*Min(?:utes?)?\s*:?\s*(\d+)\s*Sec', section, re.I)
    if not match:
        raise RuntimeError('Stash countdown not found; website layout may have changed.')
    d,h,m,s = map(int, match.groups())
    if not (0 <= d <= 60 and 0 <= h < 24 and 0 <= m < 60 and 0 <= s < 60) or not any((d,h,m,s)):
        raise RuntimeError('Invalid or zero countdown; no prediction published.')
    target = datetime.now(timezone.utc).timestamp() + d*86400+h*3600+m*60+s
    # Round to nearest minute to avoid tiny scrape timing differences.
    updated = re.search(r'Sale dates last updated:\s*(\d{4}-\d{2}-\d{2})', body, re.I)
    return round(target/60)*60, updated.group(1) if updated else 'Unknown'

def discord(method, suffix='', **kwargs):
    url = os.environ['DISCORD_WEBHOOK_URL'].rstrip('/') + suffix
    try:
        response = requests.request(method, url, timeout=30, **kwargs)
    except requests.RequestException:
        raise RuntimeError('Discord network request failed') from None
    if response.status_code not in (200, 204, 404):
        raise RuntimeError(f'Discord HTTP {response.status_code}')
    return response

def save(state):
    STATE.write_text(json.dumps(state, indent=2)+'\n')

def main():
    target, updated = prediction()
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    now = int(datetime.now(timezone.utc).timestamp())
    if abs(target-state.get('target', 0)) > 600:
        state['target'] = target
        state['sent'] = []
    else:
        target = state['target']
    remaining = target-now
    embed = {'title':'Path of Exile 2 | Stash Tab Sale Tracker', 'color': 0xC5A059,
             'url':SOURCE, 'description':'Estimated from the community tracker. Not an official sale announcement.',
             'fields':[{'name':'Next predicted sale','value':f'<t:{target}:F>','inline':False},
                       {'name':'Countdown','value':f'<t:{target}:R>','inline':True},
                       {'name':'Source data updated','value':updated,'inline':True},
                       {'name':'Last checked','value':f'<t:{now}:R>','inline':False}],
             'footer':{'text':'Predictions can change • Check the official PoE 2 shop'}}
    banner = os.getenv('BANNER_URL', '').strip() or DEFAULT_BANNER_URL
    if banner: embed['image'] = {'url':banner}
    payload = {'embeds':[embed], 'allowed_mentions':{'parse':[]}}
    response = None
    if state.get('message_id'):
        response = discord('PATCH', '/messages/'+state['message_id'], json=payload)
    if response is None or response.status_code == 404:
        response = discord('POST', '?wait=true', json=payload)
        if response.status_code != 200: raise RuntimeError('Could not create tracker message')
        state['message_id'] = response.json()['id']
    save(state)
    thresholds = [168,24,1]
    due = [x for x in thresholds if 0 < remaining <= x*3600 and x not in state.get('sent',[])]
    if due:
        threshold = min(due)
        role = os.getenv('DISCORD_ROLE_ID', '').strip() or DEFAULT_ROLE_ID
        if role and not role.isdigit(): raise RuntimeError('Role ID must contain only digits')
        prefix = f'<@&{role}> ' if role else ''
        response = discord('POST','?wait=true',json={'content':f'{prefix}🔔 **PoE 2 predicted stash tab sale:** <t:{target}:R> (<t:{target}:F>). This is an estimate, not confirmation.', 'allowed_mentions':{'parse':[], 'roles':[role] if role else []}})
        if response.status_code != 200: raise RuntimeError('Could not send alert')
        state['sent'] = sorted(set(state.get('sent',[])+due))
        save(state)
    print('Tracker updated successfully.')

if __name__ == '__main__': main()
