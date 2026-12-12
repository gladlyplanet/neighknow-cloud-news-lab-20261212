const LAB = 'gladlyplanet/neighknow-cloud-news-lab-20261212';
const REPO = 'https://api.github.com/repos/' + LAB;
const PAGES = 'https://gladlyplanet.github.io/neighknow-cloud-news-lab-20261212/';
const encoder = new TextEncoder();
export const CRON = '17 4 * * *';

function localDate(seconds) {
  return new Date((seconds + 8 * 3600) * 1000).toISOString().slice(0, 10);
}

export async function signature(secret, date, seconds) {
  const key = await crypto.subtle.importKey('raw', encoder.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const mac = await crypto.subtle.sign('HMAC', key, encoder.encode(LAB + '\n' + date + '\n' + seconds));
  return [...new Uint8Array(mac)].map(byte => byte.toString(16).padStart(2, '0')).join('');
}

async function fetchJSON(send, url, options) {
  const response = await send(url, { ...options, redirect: 'error' });
  if (response.status === 404) return null;
  if (response.status !== 200) throw new Error('upstream status ' + response.status);
  const body=await response.text();
  if(body.length>600_000)throw new Error('response exceeds limit');
  return JSON.parse(body);
}

export async function checkRecovery(env, controller, send = fetch, now = Date.now()) {
  const seconds = Math.floor(controller.scheduledTime / 1000);
  const day = localDate(seconds);
  if (controller.cron !== CRON || day !== localDate(Math.floor(now / 1000)) ||
      now < controller.scheduledTime || now - controller.scheduledTime > 60 * 60 * 1000) return 'outside-window';
  if (typeof env.LAB_ACTIONS_TOKEN !== 'string' || env.LAB_ACTIONS_TOKEN.length < 20 ||
      !/^[a-f0-9]{64}$/.test(env.LAB_RECOVERY_HMAC ?? '')) return 'missing-isolated-credentials';
  const gh = { headers: { Authorization: 'Bearer ' + env.LAB_ACTIONS_TOKEN,
    Accept: 'application/vnd.github+json', 'User-Agent': 'NeighKnow isolated recovery', 'X-GitHub-Api-Version': '2022-11-28' } };
  const pub = { headers: { 'Cache-Control': 'no-cache' } };
  const state = await fetchJSON(send, REPO + '/contents/checks/' + day + '.json?ref=data', pub);
  const manifest = await fetchJSON(send, PAGES + 'manifest.json?watch=' + seconds, pub);
  if (state) {
    const bytes=Uint8Array.from(atob(state.content), char=>char.charCodeAt(0));
    const value=JSON.parse(new TextDecoder().decode(bytes));
    const receipt=value.receipt;
    if (receipt?.day===day && manifest?.day===day && manifest?.mode==='daily' &&
        receipt?.hash===manifest?.sha256 && /^(schedule|cloudflare-cron)$/.test(receipt.event ?? '') &&
        /^\d+$/.test(String(receipt.verifiedRunId)) && /^[a-f0-9]{64}$/.test(receipt.hash ?? '')) return 'already-verified';
  }

  const runs = await fetchJSON(send, REPO + '/actions/workflows/daily.yml/runs?branch=main&per_page=20', gh);
  if (!Array.isArray(runs?.workflow_runs)) throw new Error('could not verify workflow state');
  let previousAttempts = 0;
  for (const run of runs.workflow_runs) {
    if (run.status !== 'completed' && (run.event === 'schedule' || (run.display_title ?? '').includes('cloudflare-cron'))) return 'daily-in-progress';
    if ((run.display_title ?? '').includes('cloudflare-cron / ' + day)) previousAttempts++;
  }
  if (previousAttempts >= 2) return 'recovery-attempt-limit';
  const ticket = await signature(env.LAB_RECOVERY_HMAC, day, seconds);
  const sent = await send(REPO + '/actions/workflows/daily.yml/dispatches', {
    method:'POST', redirect:'error', headers: { ...gh.headers, 'Content-Type':'application/json' },
    body: JSON.stringify({ ref: 'main', return_run_details: true, inputs:{
      mode:'cloudflare-cron', planned_date:day, scheduled_at:String(seconds), ticket,
    } })
  });
  if (![200,204].includes(sent.status)) throw new Error('dispatch status ' + sent.status);
  return 'dispatched';
}

export default {
  scheduled(controller, env, ctx) {
    ctx.waitUntil(checkRecovery(env, controller).then(result => {
      console.log(JSON.stringify({ result, cron:controller.cron, scheduledTime:new Date(controller.scheduledTime).toISOString() }));
    }));
  },
};
