const uid = () => crypto.randomUUID();
const now = () => new Date().toISOString();
const shanghaiDate = (offset = 0) => {
  const d = new Date();
  d.setUTCDate(d.getUTCDate() + offset);
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).format(d);
};

let sessions = [];
let runs = new Map();
let plans = new Map();

function createMockSession(title) {
  const id = uid();
  const session = {
    id,
    title: title || '新的旅行规划',
    created_at: now(),
    messages: [],
    run_id: null,
    requirements: null,
    requirements_draft: null,
    trip_card: null,
    message_count: 0,
  };
  sessions.unshift(session);
  return session;
}

function createMockRun(sessionId) {
  const id = uid();
  const events = [
    { node: 'intake', status: 'success', repair_round: 0, created_at: now() },
    { node: 'planner', status: 'success', repair_round: 0, created_at: now() },
    { node: 'validator', status: 'success', repair_round: 0, created_at: now() },
    { node: 'reporter', status: 'success', repair_round: 0, created_at: now() },
  ];
  const run = {
    id,
    session_id: sessionId,
    status: 'completed',
    created_at: now(),
    events,
    simple: false,
    requirements: { version: 1, origin: '北京', destination: '青岛', departure: shanghaiDate(1), returning: shanghaiDate(3), people: 2, budget_cents: 200000 },
    quality_metrics: { repair_summary: null },
  };
  runs.set(id, run);
  return run;
}

const mockHandlers = {
  'GET /sessions': () => {
    if (!sessions.length) createMockSession('青岛周末两日游');
    return sessions.map(s => ({ id: s.id, title: s.title, created_at: s.created_at, message_count: s.messages.length, run_id: s.run_id }));
  },

  'GET /health': () => ({
    status: 'ok',
    model_configured: true,
    voice_input: null,
    version: '1.0.0-mock',
  }),

  'GET /tools': () => ([
    { id: 'railway', name: '铁路查询', url: 'mock://railway', auth_mode: 'none', capabilities: ['search_trains', 'check_schedule'], enabled: true, allowed_tools: ['search_trains', 'check_schedule'] },
    { id: 'weather', name: '天气查询', url: 'mock://weather', auth_mode: 'none', capabilities: ['get_forecast', 'get_current'], enabled: true, allowed_tools: ['get_forecast', 'get_current'] },
    { id: 'places', name: '景点推荐', url: 'mock://places', auth_mode: 'none', capabilities: ['search_places', 'get_details'], enabled: true, allowed_tools: ['search_places', 'get_details'] },
    { id: 'hotel', name: '酒店查询', url: 'mock://hotel', auth_mode: 'none', capabilities: ['search_hotels', 'get_rates'], enabled: true, allowed_tools: ['search_hotels', 'get_rates'] },
    { id: 'budget', name: '预算计算', url: 'mock://budget', auth_mode: 'none', capabilities: ['estimate_cost', 'breakdown'], enabled: true, allowed_tools: ['estimate_cost', 'breakdown'] },
  ]),

  'POST /sessions': (body) => {
    const title = body?.text ? body.text.slice(0, 30) : '新的旅行规划';
    return createMockSession(title);
  },

  'GET /sessions/:id': (params) => {
    const s = sessions.find(x => x.id === params.id);
    return s || createMockSession('示例对话');
  },

  'POST /sessions/:id/messages': (body, params) => {
    const s = sessions.find(x => x.id === params.id);
    if (!s) return createMockSession('新对话');
    const userMsg = { id: uid(), role: 'user', text: body.text, created_at: now(), kind: 'text' };
    const assistantMsg = {
      id: uid(), role: 'assistant', created_at: now(), kind: 'text',
      text: `好的，我来帮你规划${body.text.includes('青岛') ? '青岛' : '目的地'}的行程。\n\n根据你的需求，我推荐以下安排：\n\n**第一天**\n- 上午：抵达目的地，入住酒店\n- 下午：游览主要景点\n- 晚上：品尝当地美食\n\n**第二天**\n- 全天：深度游览，体验当地文化\n\n需要我生成详细路书吗？`,
    };
    s.messages.push(userMsg, assistantMsg);
    s.message_count = s.messages.length;
    s.title = body.text.slice(0, 30);
    const run = createMockRun(s.id);
    s.run_id = run.id;
    return s;
  },

  'GET /runs/:id': (params) => {
    const r = runs.get(params.id);
    if (r) return r;
    return createMockRun('mock');
  },

  'POST /sessions/:id/queries': (body, params) => {
    const s = sessions.find(x => x.id === params.id);
    if (s) {
      const run = createMockRun(s.id);
      s.run_id = run.id;
      return { ...run, query_card: { id: uid(), message_id: uid(), type: 'travel_query', data: body } };
    }
    return createMockRun('mock');
  },

  'DELETE /sessions/:id/query-card': (_, params) => {
    const s = sessions.find(x => x.id === params.id);
    if (s) s.query_card = null;
    return s || sessions[0];
  },

  'DELETE /sessions/:id/trip-card': (_, params) => {
    const s = sessions.find(x => x.id === params.id);
    if (s) s.trip_card = null;
    return s || sessions[0];
  },

  'POST /sessions/:id/requirements': (body, params) => {
    const s = sessions.find(x => x.id === params.id);
    if (s) {
      s.requirements = body.values;
      s.requirements_draft = null;
    }
    return s || { requirements: body.values, messages: [] };
  },

  'POST /sessions/:id/runs': (body, params) => {
    const s = sessions.find(x => x.id === params.id);
    const run = createMockRun(params.id);
    if (s) s.run_id = run.id;
    return run;
  },

  'POST /runs/:id/commands/:cmd': (_, params) => {
    const r = runs.get(params.id);
    if (r) {
      if (params.cmd === 'pause') r.status = 'paused';
      else if (params.cmd === 'resume') r.status = 'running';
      else if (params.cmd === 'cancel') r.status = 'cancelled';
    }
    return r || { status: 'ok' };
  },

  'POST /runs/:id/responses': (_, params) => {
    const r = runs.get(params.id);
    if (r) r.status = 'completed';
    return r || { status: 'completed' };
  },

  'GET /plans/:id': (params) => {
    if (plans.has(params.id)) return plans.get(params.id);
    const plan = {
      id: params.id,
      markdown: `# 旅行详细路书\n\n## 行程概览\n\n- **出发地：** 北京\n- **目的地：** 青岛\n- **出行时间：** ${shanghaiDate(1)} 至 ${shanghaiDate(3)}\n- **人数：** 2 人\n- **预算：** ¥2,000\n\n---\n\n## 第一天：抵达与老城探索\n\n### 交通\n- 北京南 → 青岛北，G207 次，08:00-12:30，二等座 ¥315×2\n\n### 住宿\n- 青岛栈桥附近海景酒店，大床房，¥380/晚\n\n### 景点\n- **栈桥**（免费）— 青岛标志性景点，漫步海边\n- **中山路老街**（免费）— 百年商业街，感受老城风貌\n\n### 餐饮\n- 午餐：船歌鱼水饺（人均 ¥65）\n- 晚餐：原浆啤酒+海鲜烧烤（人均 ¥120）\n\n---\n\n## 第二天：崂山一日游\n\n### 交通\n- 市区→崂山，旅游专线，¥15×2\n\n### 景点\n- **崂山风景区**（门票 ¥90×2）— 海上名山第一\n- 太清宫、仰口游览区\n\n### 餐饮\n- 午餐：崂山农家宴（人均 ¥80）\n- 晚餐：返回市区，台东步行街小吃（人均 ¥50）\n\n---\n\n## 预算明细\n\n| 项目 | 金额 |\n|------|------|\n| 交通（往返高铁） | ¥1,260 |\n| 住宿（1晚） | ¥380 |\n| 景点门票 | ¥180 |\n| 餐饮 | ¥630 |\n| 市内交通 | ¥60 |\n| **合计** | **¥2,510** |\n\n---\n\n> 路书由衡行未来·小序智能生成`,
      map_data: {
        version: 1, title: '北京 → 青岛', destination: '青岛', departure: shanghaiDate(1), returning: shanghaiDate(3), partial: false,
        disclaimer: '按活动坐标显示相对位置；虚线仅表示当天行程顺序，不是实际道路或导航路线。',
        days: [
          { index: 1, date: shanghaiDate(1), theme: '老城与海岸线', weather: { available: true, summary: '白天多云，夜间晴；16～23℃。', clothing: '长袖和薄外套，便于随时增减。', level: 'normal', warning: '' }, stops: [
            { id: 'mock-d1-a', name: '栈桥', kind_label: '户外活动', time: '09:30', travel_mode: 'walking', transfer_minutes: 20, point: [120.36, 36.06], note: '海边风大，注意保暖。' },
            { id: 'mock-d1-b', name: '中山路', kind_label: '午餐', time: '12:20', travel_mode: 'walking', transfer_minutes: 15, point: [120.34, 36.08], note: '' },
            { id: 'mock-d1-c', name: '信号山公园', kind_label: '户外活动', time: '14:00', travel_mode: 'driving', transfer_minutes: 25, point: [120.33, 36.09], note: '' },
            { id: 'mock-d1-d', name: '台东夜市', kind_label: '晚餐', time: '18:00', travel_mode: 'transit', transfer_minutes: 30, point: [120.32, 36.1], note: '' }
          ] },
          { index: 2, date: shanghaiDate(2), theme: '崂山一日游', weather: { available: true, summary: '白天晴，夜间多云；17～25℃。', clothing: '轻薄透气服装，带防晒用品和饮水。', level: 'normal', warning: '' }, stops: [
            { id: 'mock-d2-a', name: '崂山风景区', kind_label: '户外活动', time: '09:00', travel_mode: 'driving', transfer_minutes: 45, point: [120.62, 36.18], note: '山路较多，建议穿防滑鞋。' },
            { id: 'mock-d2-b', name: '太清宫', kind_label: '行程安排', time: '13:30', travel_mode: 'driving', transfer_minutes: 20, point: [120.67, 36.2], note: '' }
          ] },
          { index: 3, date: shanghaiDate(3), theme: '返程', weather: { available: false, summary: '天气待确认，出发前请再次查看最新预报。', clothing: '建议分层穿衣，备一件薄外套和雨具。', level: 'normal', warning: '' }, stops: [
            { id: 'mock-d3-a', name: '青岛站', kind_label: '交通 / 接驳', time: '14:30', travel_mode: 'driving', transfer_minutes: 40, point: [120.42, 36.07], note: '建议提前 45 分钟到站。' }
          ] }
        ]
      },
      quality: { score: 92, issues: [] },
      validation: { passed: true, checks: ['交通可行', '预算合理', '时间充足'] },
      created_at: now(),
    };
    plans.set(params.id, plan);
    return plan;
  },

  'DELETE /sessions/:id': (_, params) => {
    sessions = sessions.filter(x => x.id !== params.id);
    return sessions;
  },
};

function matchRoute(method, path) {
  const clean = path.replace(/^\//, '');
  const parts = clean.split('/');
  for (const [key, handler] of Object.entries(mockHandlers)) {
    const [m, ...routeParts] = key.split(' ');
    if (m !== method) continue;
    if (routeParts.length !== parts.length) continue;
    const params = {};
    let match = true;
    for (let i = 0; i < routeParts.length; i++) {
      if (routeParts[i].startsWith(':')) {
        params[routeParts[i].slice(1)] = parts[i];
      } else if (routeParts[i] !== parts[i]) {
        match = false;
        break;
      }
    }
    if (match) return { handler, params };
  }
  return null;
}

export async function mockApi(path, body, method) {
  const m = method || (body ? 'POST' : 'GET');
  const matched = matchRoute(m, path);
  if (!matched) {
    console.warn('[mock] unmatched:', m, path);
    return null;
  }
  const { handler, params } = matched;
  const result = handler(body, params);
  return result;
}

export function isMockMode() {
  return true;
}
