import exec from 'k6/execution';
import http from 'k6/http';
import { sleep } from 'k6';
import { Counter, Rate, Trend } from 'k6/metrics';

const origin = __ENV.GATE_ORIGIN;
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin ?? '')) {
  throw new Error('Gate performance scenarios only accept an isolated loopback server');
}

const scenario = __ENV.GATE_SCENARIO;
const vus = Number(__ENV.GATE_VUS);
const pollSeconds = Number(__ENV.GATE_POLL_MS ?? '250') / 1000;
const latencyLimit = scenario === 'read' ? 300 : 8000;
const success = new Rate('gate_success');
const journey = new Trend('gate_journey_ms', true);
const toWaiting = new Trend('gate_create_to_waiting_ms', true);
const deploy = new Trend('gate_decision_to_deploy_ms', true);
const afterAck = new Trend('gate_ack_to_deploy_ms', true);
const polls = new Trend('gate_workflow_polls');
const started = new Counter('gate_started');
const completed = new Counter('gate_completed');
const requests = new Counter('gate_http_requests');
const failures = new Counter('gate_journey_errors');
const operations = Object.fromEntries(
  ['list', 'detail', 'form', 'create', 'review', 'decide', 'poll'].map(name => [
    name, { time: new Trend(`gate_${name}_ms`, true), count: new Counter(`gate_${name}_requests`) },
  ]),
);

export const options = {
  scenarios: {
    gate: {
      executor: 'constant-arrival-rate',
      rate: Number(__ENV.GATE_RATE),
      timeUnit: '5s',
      duration: `${__ENV.GATE_SECONDS}s`,
      preAllocatedVUs: vus,
      maxVUs: vus,
      gracefulStop: '20s',
    },
  },
  setupTimeout: '90s',
  summaryTrendStats: ['min', 'med', 'avg', 'p(95)', 'p(99)', 'max', 'count'],
  thresholds: {
    gate_success: ['rate==1'],
    gate_journey_ms: [`p(95)<${latencyLimit}`],
    dropped_iterations: ['count==0'],
    // Declaring submetrics makes k6 include the status counts in handleSummary.
    ...Object.fromEntries(['200', '302', '303', 'other_2xx', 'other_3xx', '4xx', '5xx', 'transport']
      .map(status => [`gate_http_requests{status:${status}}`, ['count>=0']])),
    ...Object.fromEntries(['http', 'contract', 'waiting_timeout', 'deploy_timeout', 'workflow_failed']
      .map(reason => [`gate_journey_errors{reason:${reason}}`, ['count==0']])),
  },
};

function request(method, path, jar, data, operation) {
  const headers = { Accept: 'text/html' };
  if (data !== undefined) {
    const token = jar.cookiesForURL(origin)['XSRF-TOKEN']?.[0];
    if (!token) {
      throw new Error('Missing session CSRF cookie');
    }
    headers['Content-Type'] = 'application/json';
    headers['X-XSRF-TOKEN'] = decodeURIComponent(token);
  }
  const response = http.request(
    method, origin + path, data === undefined ? null : JSON.stringify(data),
    { jar, headers, redirects: 0, timeout: '4s' },
  );
  if (operation) {
    const status = response.status;
    let bucket = 'transport';
    if ([200, 302, 303].includes(status)) {
      bucket = String(status);
    } else if (status >= 200 && status < 400) {
      bucket = `other_${Math.floor(status / 100)}xx`;
    } else if (status >= 400) {
      bucket = `${Math.floor(status / 100)}xx`;
    }
    requests.add(1, { status: bucket });
    operations[operation].count.add(1);
    operations[operation].time.add(response.timings.duration);
  }
  return response;
}

function failure(reason, message) {
  const error = new Error(message);
  error.reason = reason;
  return error;
}

function props(response) {
  if (response.status !== 200) {
    throw failure('http', `Expected page HTTP 200, received ${response.status}`);
  }
  const page = /<script data-page="app" type="application\/json">(.*?)<\/script>/.exec(response.body);
  if (!page) {
    throw new Error('Missing Inertia page');
  }
  return JSON.parse(page[1]).props;
}

function redirect(response) {
  if (response.status !== 302 && response.status !== 303) {
    throw failure('http', `Expected redirect, received ${response.status}`);
  }
  const location = response.headers.Location;
  return location.startsWith(origin + '/') ? location.slice(origin.length) : location;
}

function signIn(email) {
  const jar = new http.CookieJar();
  props(request('GET', '/login', jar));
  const destination = redirect(request('POST', '/login', jar, { email, password: 'gate-demo-2026' }));
  if (destination !== '/approvals' || props(request('GET', destination, jar)).user.email !== email) {
    throw new Error('Unexpected user after login');
  }
  return jar;
}

function restore(cookies) {
  const jar = new http.CookieJar();
  for (const [name, values] of Object.entries(cookies)) {
    jar.set(origin, name, values[0]);
  }
  return jar;
}

function submit(jar, version, measured = false) {
  const form = props(request('GET', '/approvals/new', jar, undefined, measured ? 'form' : undefined));
  const path = redirect(request('POST', '/approvals', jar, {
    submission_key: form.submission_key,
    service: 'checkout',
    environment: 'homologacao',
    version,
    justification: 'Synthetic performance fixture.',
  }, measured ? 'create' : undefined));
  if (!/^\/approvals\/\d+$/.test(path)) {
    throw new Error('Submission did not open a new approval');
  }
  return path;
}

export function setup() {
  const sessions = [];
  let fixture;
  // The demo throttles login attempts; read-only VUs can reuse these sessions.
  const sessionCount = scenario === 'read' ? Math.min(vus, 10) : vus;
  for (let index = 0; index < sessionCount; index++) {
    const writer = signIn('alice@gate.test');
    const reviewer = scenario === 'workflow' ? signIn('bruno@gate.test') : null;
    if (index === 0) {
      fixture = submit(writer, 'bench-warmup');
      // Make sure migrations, the relay and the queue worker are ready before measuring.
      for (let attempt = 0; attempt < 70; attempt++) {
        const info = props(request('GET', fixture, writer));
        if (info.workflow_status === 'waiting') {
          break;
        }
        if (attempt === 69) {
          throw new Error('Warmup workflow did not reach waiting');
        }
        sleep(1);
      }
    }
    sessions.push({
      writer: writer.cookiesForURL(origin),
      reviewer: reviewer?.cookiesForURL(origin),
    });
  }
  return { sessions, fixture };
}

function readApproval(writer, fixture) {
  const queue = props(request('GET', '/approvals?status=pending', writer, undefined, 'list'));
  const item = props(request('GET', fixture, writer, undefined, 'detail'));
  if (!queue.approvals.some((approval) => approval.id === item.approval.id)) {
    throw new Error('Fixture missing from filtered list');
  }
}

function runApproval(writer, reviewer) {
  const path = submit(writer, 'bench-run', true);
  const created = Date.now();
  let approval;
  let waitingPolls = 0;
  do {
    if (waitingPolls > 0) {
      sleep(pollSeconds);
    }
    approval = props(request('GET', path, reviewer, undefined, 'review'));
    waitingPolls += 1;
    if (approval.workflow_status === 'failed') {
      throw failure('workflow_failed', 'Workflow failed before the decision');
    }
  } while (approval.workflow_status !== 'waiting' && Date.now() - created < 4000);
  if (approval.workflow_status !== 'waiting') {
    throw failure('waiting_timeout', 'Workflow did not suspend before the decision');
  }
  toWaiting.add(Date.now() - created);
  if (!approval.can_decide) {
    throw new Error('Assigned reviewer cannot decide');
  }
  const start = Date.now();
  const destination = redirect(request('POST', `${path}/decision`, reviewer, {
    outcome: 'approved',
    decision_key: approval.decision_key,
  }, 'decide'));
  const acknowledged = Date.now();
  if (destination !== path) {
    throw new Error('Decision returned an unexpected redirect');
  }
  let deployPolls = 0;
  while (Date.now() - acknowledged < 12000) {
    const result = props(request('GET', path, writer, undefined, 'poll'));
    deployPolls += 1;
    if (result.deployed_at && result.workflow_status === 'completed') {
      const observed = Date.now();
      deploy.add(observed - start);
      afterAck.add(observed - acknowledged);
      polls.add(waitingPolls + deployPolls);
      return;
    }
    if (result.workflow_status === 'failed') {
      throw failure('workflow_failed', 'Workflow failed after the decision');
    }
    sleep(pollSeconds);
  }
  throw failure('deploy_timeout', 'Timed out waiting for the simulated deployment');
}

export default function ({ sessions, fixture }) {
  started.add(1);
  const start = Date.now();
  try {
    const session = sessions[(exec.vu.idInInstance - 1) % sessions.length];
    const writer = restore(session.writer);
    if (scenario === 'read') {
      readApproval(writer, fixture);
    } else {
      runApproval(writer, restore(session.reviewer));
    }
    success.add(true);
    completed.add(1);
  } catch (error) {
    success.add(false);
    failures.add(1, { reason: error.reason ?? 'contract' });
    console.error(`${scenario}: ${error.message}`);
  } finally {
    journey.add(Date.now() - start);
  }
}

export function handleSummary({ metrics, options, state }) {
  // k6 also passes setup data here, including the benchmark's session cookies.
  return { [__ENV.GATE_K6_RESULT]: JSON.stringify({ metrics, options, state }, null, 2) };
}
