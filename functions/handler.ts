type Json = Record<string, unknown>;

type Message = {
  id: string;
  role: "user" | "assistant";
  text: string;
  created_at: string;
  kind: string;
  plan_id?: string;
};

type Session = {
  id: string;
  title: string;
  created_at: string;
  messages: Message[];
  run_id: string | null;
  requirements: Json | null;
  requirements_draft: Json | null;
  trip_card: Json | null;
  message_count: number;
};

type RunEvent = {
  node: string;
  status: string;
  repair_round: number;
  created_at: string;
};

type Run = {
  id: string;
  session_id: string;
  status: string;
  created_at: string;
  events: RunEvent[];
  simple: boolean;
  requirements: Json | null;
  quality_metrics: { repair_summary: string | null };
};

type Plan = {
  id: string;
  markdown: string;
  quality: { score: number; issues: string[] };
  validation: { passed: boolean; checks: string[] };
  created_at: string;
};

const sessions = new Map<string, Session>();
const runs = new Map<string, Run>();
const plans = new Map<string, Plan>();

const uid = () => crypto.randomUUID();
const now = () => new Date().toISOString();
const shanghaiDate = (offset = 0) => {
  const d = new Date();
  d.setUTCDate(d.getUTCDate() + offset);
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(d);
};

const headers = { "Cache-Control": "no-store", "Content-Type": "application/json; charset=utf-8" };

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), { status, headers });
}

function createSession(title = "新的旅行规划"): Session {
  const session: Session = {
    id: uid(),
    title,
    created_at: now(),
    messages: [],
    run_id: null,
    requirements: null,
    requirements_draft: null,
    trip_card: null,
    message_count: 0,
  };
  sessions.set(session.id, session);
  return session;
}

function seedSample() {
  const s = createSession("青岛周末两日游");
  s.messages = [
    {
      id: uid(),
      role: "user",
      text: "帮我规划一个北京到青岛的周末两日游，预算2000元",
      created_at: now(),
      kind: "text",
    },
    {
      id: uid(),
      role: "assistant",
      text: "好的，我来帮你规划青岛周末两日游。\n\n**行程概览**\n- 出发地：北京\n- 目的地：青岛\n- 时间：本周六至周日\n- 人数：2人\n- 预算：¥2,000\n\n**第一天：老城与海岸**\n- 上午：北京南→青岛北，G207次\n- 下午：栈桥、中山路老街\n- 晚上：台东步行街美食\n\n**第二天：崂山一日游**\n- 上午：崂山风景区\n- 下午：太清宫、返程\n\n详细路书已生成，可以在「我的路书」中查看。",
      created_at: now(),
      kind: "report",
      plan_id: "sample-plan",
    },
  ];
  s.message_count = s.messages.length;
  s.requirements = {
    origin: "北京",
    destination: "青岛",
    departure: shanghaiDate(1),
    returning: shanghaiDate(3),
    people: 2,
    rooms: 2,
    budget_cents: 200000,
    preferences: ["海边", "美食"],
    hard_constraints: [],
    version: 1,
    confirmed: true,
  };
  const run = createRun(s.id);
  s.run_id = run.id;
  plans.set("sample-plan", samplePlan());
}

function createRun(sessionId: string): Run {
  const run: Run = {
    id: uid(),
    session_id: sessionId,
    status: "completed",
    created_at: now(),
    events: [
      { node: "intake", status: "success", repair_round: 0, created_at: now() },
      { node: "planner", status: "success", repair_round: 0, created_at: now() },
      { node: "validator", status: "success", repair_round: 0, created_at: now() },
      { node: "reporter", status: "success", repair_round: 0, created_at: now() },
    ],
    simple: false,
    requirements: null,
    quality_metrics: { repair_summary: null },
  };
  runs.set(run.id, run);
  return run;
}

function samplePlan(): Plan {
  return {
    id: "sample-plan",
    markdown: `# 青岛周末两日游 · 详细路书

## 行程概览

| 项目 | 内容 |
|------|------|
| 出发地 | 北京 |
| 目的地 | 青岛 |
| 出行时间 | ${shanghaiDate(1)} 至 ${shanghaiDate(3)} |
| 出行人数 | 2 人 |
| 总预算 | ¥2,000 |

---

## 第一天：老城与海岸

### 交通安排
- **去程**：北京南 → 青岛北，G207 次，08:00 — 12:30
- 二等座：¥315 × 2 = **¥630**

### 住宿安排
- **青岛栈桥海景酒店**，大床房 1 晚
- 价格：¥380 / 晚

### 行程安排
1. **13:00 入住酒店** — 寄存行李，稍作休息
2. **14:00 栈桥风景区** — 漫步海岸，欣赏海鸥（免费）
3. **15:30 中山路老街** — 百年商业街，感受德式建筑
4. **17:00 天主教堂广场** — 打卡青岛地标（免费）
5. **18:30 晚餐** — 船歌鱼水饺，人均 ¥65
6. **20:00 台东步行街** — 夜市小吃、啤酒文化

### 当日预算
| 项目 | 金额 |
|------|------|
| 高铁 | ¥630 |
| 住宿 | ¥380 |
| 餐饮 | ¥370 |
| 市内交通 | ¥30 |
| 景点 | ¥0 |
| **合计** | **¥1,410** |

---

## 第二天：崂山一日游

### 交通安排
- 市区 → 崂山风景区，旅游专线
- 费用：¥15 × 2 = **¥30**

### 行程安排
1. **07:30 早餐** — 酒店附近早餐店
2. **08:30 出发前往崂山**
3. **09:30 崂山风景区** — 海上名山第一
4. **12:00 午餐** — 崂山农家宴，人均 ¥80
5. **13:30 太清宫** — 道教文化游览
6. **15:30 返程市区**
7. **17:00 青岛北 → 北京南**，G208 次

### 当日预算
| 项目 | 金额 |
|------|------|
| 交通 | ¥30 |
| 门票 | ¥180 |
| 餐饮 | ¥260 |
| **合计** | **¥470** |

---

## 总预算汇总

| 项目 | 金额 |
|------|------|
| 往返高铁 | ¥1,260 |
| 住宿（1晚） | ¥380 |
| 景点门票 | ¥180 |
| 餐饮 | ¥630 |
| 市内交通 | ¥60 |
| **总计** | **¥2,510** |

> 注：实际费用可能因车次、酒店和景区政策有所浮动。

---

## 温馨提示

- 青岛夏季为旅游旺季，建议提前 3-7 天预订车票和酒店
- 崂山景区较大，建议穿舒适的运动鞋
- 海边风大，建议携带薄外套
- 品尝海鲜时注意适量，避免肠胃不适

---

*路书由衡行未来·小序智能生成*`,
    quality: { score: 92, issues: [] },
    validation: { passed: true, checks: ["交通可行", "预算合理", "时间充足", "景点开放"] },
    created_at: now(),
  };
}

function makePlan(id: string, requirements: Json | null): Plan {
  const destination = String(requirements?.destination || "目的地");
  const origin = String(requirements?.origin || "出发地");
  const departure = String(requirements?.departure || shanghaiDate(1));
  const returning = String(requirements?.returning || shanghaiDate(3));
  const people = Number(requirements?.people || 2);
  const budget = Number(requirements?.budget_cents || 200000) / 100;
  const plan: Plan = {
    id,
    markdown: `# ${destination}旅行详细路书

## 行程概览

| 项目 | 内容 |
|------|------|
| 出发地 | ${origin} |
| 目的地 | ${destination} |
| 出行时间 | ${departure} 至 ${returning} |
| 出行人数 | ${people} 人 |
| 总预算 | ¥${budget.toFixed(0)} |

---

## 第一天：抵达与城市探索

### 交通
- ${origin} → ${destination}，高铁二等座
- 预计耗时：3-5 小时

### 住宿
- ${destination}市中心精品酒店，1 晚
- 参考价格：¥380 / 晚

### 行程
1. **中午** — 抵达${destination}，入住酒店
2. **下午** — ${destination}老城区漫步，感受城市风貌
3. **傍晚** — 当地特色餐厅晚餐
4. **晚上** — 市中心商业街自由活动

### 预算
- 交通：¥630
- 住宿：¥380
- 餐饮：¥200
- 市内交通：¥30

---

## 第二天：自然与文化

### 行程
1. **上午** — 当地著名景区游览
2. **中午** — 特色美食午餐
3. **下午** — 文化景点参观
4. **傍晚** — 返程

### 预算
- 交通：¥30
- 门票：¥180
- 餐饮：¥260

---

## 预算汇总

| 项目 | 金额 |
|------|------|
| 往返交通 | ¥1,260 |
| 住宿 | ¥380 |
| 餐饮 | ¥460 |
| 门票 | ¥180 |
| 市内交通 | ¥60 |
| **合计** | **¥2,340** |

---

*路书由衡行未来·小序智能生成*`,
    quality: { score: 90, issues: [] },
    validation: { passed: true, checks: ["交通可行", "预算合理", "时间充足"] },
    created_at: now(),
  };
  plans.set(id, plan);
  return plan;
}

const tools = [
  { id: "railway", name: "铁路查询", url: "qoder://railway", auth_mode: "none", capabilities: ["search_trains", "check_schedule"], enabled: true, allowed_tools: ["search_trains", "check_schedule"] },
  { id: "weather", name: "天气查询", url: "qoder://weather", auth_mode: "none", capabilities: ["get_forecast", "get_current"], enabled: true, allowed_tools: ["get_forecast", "get_current"] },
  { id: "places", name: "景点推荐", url: "qoder://places", auth_mode: "none", capabilities: ["search_places", "get_details"], enabled: true, allowed_tools: ["search_places", "get_details"] },
  { id: "hotel", name: "酒店查询", url: "qoder://hotel", auth_mode: "none", capabilities: ["search_hotels", "get_rates"], enabled: true, allowed_tools: ["search_hotels", "get_rates"] },
  { id: "budget", name: "预算计算", url: "qoder://budget", auth_mode: "none", capabilities: ["estimate_cost", "breakdown"], enabled: true, allowed_tools: ["estimate_cost", "breakdown"] },
];

function routePath(url: URL): string[] {
  const path = url.pathname;
  const prefix = "/functions/v1/";
  if (path.startsWith(prefix)) {
    const rest = path.slice(prefix.length);
    const slash = rest.indexOf("/");
    const suffix = slash >= 0 ? rest.slice(slash) : "";
    return suffix.split("/").filter(Boolean);
  }
  const segments = path.split("/").filter(Boolean);
  if (segments[0]?.startsWith("app")) segments.shift();
  return segments;
}

export async function handler(request: Request): Promise<Response> {
  const url = new URL(request.url);
  const parts = routePath(url);
  const method = request.method;

  try {
    if (parts.length === 0) {
      return json({ ok: true, service: "衡行未来 API", mode: "edge-mock", version: "1.0.0" });
    }

    if (parts[0] === "api") parts.shift();

    if (parts[0] === "health" && method === "GET") {
      return json({ status: "ok", model_configured: true, voice_input: null, version: "1.0.0-edge", mode: "edge-mock" });
    }

    if (parts[0] === "tools" && method === "GET") {
      return json(tools);
    }

    if (parts[0] === "sessions") {
      if (parts.length === 1 && method === "GET") {
        if (sessions.size === 0) seedSample();
        const list = [...sessions.values()].map((s) => ({
          id: s.id,
          title: s.title,
          created_at: s.created_at,
          message_count: s.messages.length,
          messages: s.messages,
          run_id: s.run_id,
          requirements: s.requirements,
          requirements_draft: s.requirements_draft,
          trip_card: s.trip_card,
        }));
        return json(list);
      }

      if (parts.length === 1 && method === "POST") {
        const body = await request.json().catch(() => ({}));
        return json(createSession(body.text ? String(body.text).slice(0, 30) : "新的旅行规划"));
      }

      const sid = parts[1];
      const session = sessions.get(sid);

      if (parts.length === 2 && method === "GET") {
        return json(session || createSession("新的旅行规划"));
      }

      if (parts.length === 2 && method === "DELETE") {
        sessions.delete(sid);
        return json({ ok: true });
      }

      if (parts[2] === "messages" && method === "POST") {
        const body = await request.json().catch(() => ({}));
        const text = String(body.text || "").slice(0, 2000);
        if (!text) return json({ detail: "消息不能为空" }, 400);
        const s = session || createSession("新的旅行规划");
        const userMessage: Message = { id: uid(), role: "user", text, created_at: now(), kind: "text" };
        const planId = uid();
        const plan = makePlan(planId, s.requirements);
        const assistantMessage: Message = {
          id: uid(),
          role: "assistant",
          text: `好的，我来帮你规划这趟旅程。\n\n**行程概览**\n- 出发地：${s.requirements?.origin || "待确认"}\n- 目的地：${s.requirements?.destination || text.includes("青岛") ? "青岛" : text.includes("西安") ? "西安" : text.includes("北京") ? "北京" : "目的地"}\n- 出行人数：${s.requirements?.people || 2} 人\n- 预算：¥${(Number(s.requirements?.budget_cents || 200000) / 100).toFixed(0)}\n\n**第一天：抵达与城市探索**\n- 上午：抵达目的地，入住酒店\n- 下午：老城区漫步，感受当地文化\n- 晚上：特色餐厅 + 商业街\n\n**第二天：自然与文化**\n- 上午：著名景区游览\n- 下午：文化景点参观，返程\n\n详细路书已生成，可以在「我的路书」中查看。`,
          created_at: now(),
          kind: "report",
          plan_id: planId,
        };
        s.messages.push(userMessage, assistantMessage);
        s.message_count = s.messages.length;
        s.title = text.slice(0, 30);
        const run = createRun(s.id);
        s.run_id = run.id;
        return json(s);
      }

      if (parts[2] === "queries" && method === "POST") {
        const body = await request.json().catch(() => ({}));
        const s = session || createSession("新的旅行规划");
        s.requirements_draft = body;
        const run = createRun(s.id);
        s.run_id = run.id;
        return json({ ...run, events: [], query_card: { id: uid(), message_id: uid(), type: "travel_query", data: body } });
      }

      if (parts[2] === "query-card" && method === "DELETE") {
        if (session) session.trip_card = null;
        return json(session || { ok: true });
      }

      if (parts[2] === "trip-card" && method === "DELETE") {
        if (session) session.trip_card = null;
        return json(session || { ok: true });
      }

      if (parts[2] === "requirements" && method === "POST") {
        const body = await request.json().catch(() => ({}));
        if (session) {
          session.requirements = body.values || null;
          session.requirements_draft = null;
        }
        return json(session || { requirements: body.values, messages: [] });
      }

      if (parts[2] === "runs" && method === "POST") {
        const body = await request.json().catch(() => ({}));
        const s = session || createSession("新的旅行规划");
        s.requirements = body.requirements || s.requirements;
        const run = createRun(s.id);
        s.run_id = run.id;
        return json({ ...run, events: [] });
      }
    }

    if (parts[0] === "runs" && parts[1]) {
      const run = runs.get(parts[1]);
      if (parts.length === 2 && method === "GET") {
        return json(run || createRun("unknown"));
      }
      if (parts[2] === "commands" && parts[3] && method === "POST") {
        if (run) {
          if (parts[3] === "pause") run.status = "paused";
          else if (parts[3] === "resume") run.status = "running";
          else if (parts[3] === "cancel") run.status = "cancelled";
        }
        return json(run || { status: "ok" });
      }
      if (parts[2] === "responses" && method === "POST") {
        if (run) run.status = "completed";
        return json(run || { status: "completed" });
      }
    }

    if (parts[0] === "plans" && parts[1] && method === "GET") {
      return json(plans.get(parts[1]) || makePlan(parts[1], null));
    }

    return json({ detail: "接口不存在" }, 404);
  } catch (error) {
    console.error("handler error", error);
    return json({ detail: "服务暂时不可用，请稍后重试" }, 500);
  }
}
