import { canBuild, isAdmin } from "./authModel.js";
import { t } from "./i18n/index.js";

// The app's addresses (#/datasets/订单/preview?v=2&p=3, #/account, #/users) and its left navigation, as plain data so both can be tested without a browser.
export const TABS = ["fields", "preview", "versions"];
/** Tab names in the current language (getters: read at use time). */
const labels = (prefix, keys) => Object.defineProperties({}, Object.fromEntries(keys.map((k) => [k, { enumerable: true, get: () => t(`nav.${prefix}.${k}`) }])));
export const TAB_LABEL = labels("tab", TABS);
export const TYPE_TABS = ["props", "views", "derived", "objects", "log", "actions"];   // 行为 last: shown only when the type has actions (typeModel.typeTabs)
export const TYPE_TAB_LABEL = labels("typeTab", TYPE_TABS);

/** `?dataset=name` on a "new" address: the dataset the page starts from (用它建管道, 用它建对象类型). */
const withDataset = (route, query) => {
  const dataset = new URLSearchParams(query).get("dataset");
  return dataset ? { ...route, dataset } : route;
};
const datasetQuery = (route) => (route.dataset ? `?dataset=${encodeURIComponent(route.dataset)}` : "");

const decode = (part) => decodeURIComponent(part);

/** An address to the page it means: {page: "home" | "qa" | "datasets" | "dataset" | "tasks" | "notfound", ...}. The empty address is the home page, where the app opens. */
export function parseRoute(hash) {
  const raw = String(hash || "").replace(/^#\/?/, "");
  const [path, query = ""] = raw.split("?");
  let parts;
  try {
    parts = path.split("/").filter(Boolean).map(decode);
  } catch {
    return { page: "notfound" };   // a broken %-escape in the name
  }
  if (!parts.length || (parts[0] === "home" && parts.length === 1)) return { page: "home" };
  if (parts[0] === "qa" && parts.length === 1) {
    const ask = (new URLSearchParams(query).get("ask") ?? "").trim();   // a question typed on the home page, asked as the Q&A page opens
    return ask ? { page: "qa", id: null, ask } : { page: "qa", id: null };
  }
  if (parts[0] === "qa" && parts.length === 2 && /^[1-9]\d*$/.test(parts[1])) return { page: "qa", id: Number(parts[1]) };   // a saved answer
  if (parts[0] === "datasets" && parts.length === 1) return { page: "datasets" };
  if (parts[0] === "documents" && parts.length <= 2) return parts.length === 1 ? { page: "documents" } : { page: "document", id: parts[1] };   // the documents that answer questions, and one of them
  if (parts[0] === "tasks" && parts.length === 1) return { page: "tasks" };
  if (parts[0] === "notices" && parts.length === 1) return { page: "notices" };
  if (parts[0] === "audit" && parts.length === 1) return { page: "audit" };   // the workspace audit log (audit_log.py): every signed-in person reads the lines the service gives them
  if (parts[0] === "needed" && parts.length === 1) return { page: "needed" };   // the team's questions we need
  if (parts[0] === "cases" && parts.length === 1) return { page: "cases" };   // a case set made elsewhere, checked against a document's rule items
  if (parts[0] === "questions" && parts.length === 1) return { page: "questions" };   // the judgement calls to rule on (question_queue)
  if (parts[0] === "schedules" && parts.length === 1) return { page: "schedules" };
  if (parts[0] === "watches" && parts.length <= 2) return parts.length === 1 ? { page: "watches" } : { page: "watch", id: /^[1-9]\d*$/.test(parts[1]) ? Number(parts[1]) : parts[1] };   // the watches, and one with its runs
  if (parts[0] === "reports" && parts.length <= 2) {   // report templates: the list, and one filled in (the report)
    if (parts.length === 1) return { page: "reports" };
    if (/^[1-9]\d*$/.test(parts[1])) return { page: "reports", id: Number(parts[1]) };
    return { page: "notfound" };
  }
  if (parts[0] === "scheduled") {   // scheduled questions and boards: the list, one with its history, and the form to schedule a saved question or a board
    if (parts.length === 1) return { page: "scheduled" };
    if (parts.length === 4 && parts[1] === "new" && (parts[2] === "question" || parts[2] === "board") && /^[1-9]\d*$/.test(parts[3])) return { page: "scheduled", make: { kind: parts[2], id: Number(parts[3]) } };
    if (parts.length === 2 && /^[1-9]\d*$/.test(parts[1])) return { page: "scheduled", id: Number(parts[1]) };
    return { page: "notfound" };
  }
  if (parts[0] === "sources" && parts.length <= 2) return parts.length === 1 ? { page: "sources" } : { page: "source", name: parts[1] };
  if ((parts[0] === "account" || parts[0] === "users" || parts[0] === "settings") &&parts.length === 1) return { page: parts[0] };
  if (parts.length === 1 && Object.hasOwn(PLANNED, parts[0])) return { page: "planned", key: parts[0] };
  if (parts[0] === "lineage" && parts.length === 1) return { page: "lineage" };
  if (parts[0] === "relations") {
    if (parts.length === 1) {
      const view = new URLSearchParams(query).get("view");
      return view === "map" ? { page: "relations", map: true } : view === "list" ? { page: "relations", list: true } : { page: "relations" };   // the list of relation cards is the default, the map is one click away
    }
    if (parts.length === 2 && parts[1] === "new") return { page: "relationnew" };   // the service refuses a relation called new, so this address is never a relation
    if (parts.length === 3 && parts[2] === "edit") return { page: "relationedit", id: parts[1] };
    if (parts.length === 2) return { page: "relation", id: parts[1] };
    return { page: "notfound" };
  }
  if (parts.length === 1 && (parts[0] === "confirm" || parts[0] === "permissions" || parts[0] === "model")) return { page: parts[0] };
  if (parts[0] === "confirm" && parts.length === 4 && parts[1] === "group" && /^[1-9]\d*$/.test(parts[3])) return { page: "confirmgroup", dataset: parts[2], version: Number(parts[3]) };   // what one version of a dataset moved, confirmed together
  if (parts[0] === "pipelines") {
    if (parts.length === 1) return { page: "pipelines" };
    if (parts.length === 2 && parts[1] === "new") return withDataset({ page: "pipelinenew" }, query);   // the service refuses a pipeline called new
    const view = parts[2] ?? "edit";
    if (parts.length === 2) return { page: "pipeline", name: parts[1], view };
    if (parts.length === 3 && ["runs", "history", "confirm"].includes(view)) return { page: "pipeline", name: parts[1], view };
    if (parts.length === 4 && view === "runs" && /^[1-9]\d*$/.test(parts[3])) return { page: "pipeline", name: parts[1], view: "run", run: Number(parts[3]) };
    return { page: "notfound" };
  }
  if (parts[0] === "agents" && parts.length === 1) return { page: "agents" };
  if (parts[0] === "mcp-servers" && parts.length === 1) return { page: "mcpservers" };   // outside MCP servers an agent may call (outside_mcp.py)
  if (parts[0] === "memory" && parts.length === 1) return { page: "memory" };   // the team's memory items and this person's switch (memory_items.py)
  if (parts[0] === "skills" && parts.length <= 2) return parts.length === 1 ? { page: "skills" } : { page: "skill", id: parts[1] };   // the skill library, and one skill (skill_library.py)
  if (parts[0] === "functions" && parts.length <= 2) return parts.length === 1 ? { page: "functions" } : { page: "function", id: parts[1] };   // the team's published functions, and one of them (published_functions.py)
  if (parts[0] === "profiles" && parts.length === 1) return { page: "profiles" };   // the team's agents (agent_profiles.py)
  if (parts[0] === "agent-link" && parts.length === 2) return { page: "agentlink", token: parts[1] };   // a shared agent, opened by a person it names (profile_links.py); the token never leaves the browser in a request line
  if (parts[0] === "boards") {
    if (parts.length === 1) return { page: "boards" };
    if (parts.length === 2 && parts[1] === "new") return { page: "boardnew" };   // a board's address is its number, so this one is never a board
    if (/^[1-9]\d*$/.test(parts[1] ?? "")) {
      if (parts.length === 2) return { page: "board", id: Number(parts[1]) };
      if (parts.length === 3 && parts[2] === "edit") return { page: "boardedit", id: Number(parts[1]) };
    }
    return { page: "notfound" };
  }
  if (parts[0] === "pages") {   // low-code pages (app_pages.py): a page's address is its number, so "new" is never a page
    if (parts.length === 1) return { page: "apppages" };
    if (parts.length === 2 && parts[1] === "new") return { page: "apppagenew" };
    if (/^[1-9]\d*$/.test(parts[1] ?? "")) {
      if (parts.length === 2) return { page: "apppage", id: Number(parts[1]) };
      if (parts.length === 3 && parts[2] === "edit") return { page: "apppageedit", id: Number(parts[1]) };
    }
    return { page: "notfound" };
  }
  if (parts[0] === "types") {
    if (parts.length === 1) return { page: "types" };
    if (parts.length === 2 && parts[1] === "new") return withDataset({ page: "typenew" }, query);   // the service refuses a type called new, so this address is never a type
    if (parts.length === 3 && parts[2] === "edit") return { page: "typeedit", id: parts[1] };
    const tab = parts[2] ?? "props";
    if (tab === "objects" && parts.length === 4 && /^[1-9]\d*$/.test(parts[3])) return { page: "object", id: parts[1], n: Number(parts[3]) };   // one object, by its row number in the data
    const p = new URLSearchParams(query).get("p");
    const q = new URLSearchParams(query).get("q");   // the explorer's query (a pivot arrives this way)
    if (parts.length <= 3 && TYPE_TABS.includes(tab)) return { page: "type", id: parts[1], tab, pageNo: /^[1-9]\d*$/.test(p ?? "") ? Number(p) : 1, ...(tab === "objects" && q ? { q } : {}) };
    return { page: "notfound" };
  }
  if (parts[0] === "datasets" && parts.length <= 3) {
    const tab = parts[2] ?? "fields";
    if (!TABS.includes(tab)) return { page: "notfound" };
    const v = new URLSearchParams(query).get("v");
    const p = new URLSearchParams(query).get("p");
    return { page: "dataset", name: parts[1], tab, version: /^\d+$/.test(v ?? "") ? Number(v) : null, pageNo: /^[1-9]\d*$/.test(p ?? "") ? Number(p) : 1 };
  }
  return { page: "notfound" };
}

/** Where the app opens after the sign-in form: the home page. Only a session that ran out while the person was working returns to the address they were at. */
export const afterSignIn = (hash, ended) => ((ended || parseRoute(hash).page === "agentlink") && hash && hash !== "#/" ? hash : "#/home");   // a shared agent's link opened before signing in: back to it after

/** Whether a visited address is kept in the recent list: not a shared agent's link, whose address holds the link's secret. */
export const keptInRecents = (route) => route.page !== "agentlink";

/** The address of a route; the inverse of parseRoute. */
export function hrefFor(route) {
  if (route.page === "home") return "#/home";
  if (route.page === "qa") return route.id ? `#/qa/${route.id}` : route.ask ? `#/qa?ask=${encodeURIComponent(route.ask)}` : "#/qa";
  if (route.page === "tasks" || route.page === "notices" || route.page === "audit" || route.page === "needed" || route.page === "profiles" || route.page === "cases" || route.page === "questions" || route.page === "account" || route.page === "users" || route.page === "settings" || route.page === "sources" || route.page === "schedules") return `#/${route.page}`;
  if (route.page === "source") return `#/sources/${encodeURIComponent(route.name)}`;
  if (route.page === "documents") return "#/documents";
  if (route.page === "reports") return route.id ? `#/reports/${route.id}` : "#/reports";
  if (route.page === "scheduled") return route.make ? `#/scheduled/new/${route.make.kind}/${route.make.id}` : route.id ? `#/scheduled/${route.id}` : "#/scheduled";
  if (route.page === "watches") return "#/watches";
  if (route.page === "watch") return `#/watches/${encodeURIComponent(route.id)}`;
  if (route.page === "document") return `#/documents/${encodeURIComponent(route.id)}`;
  if (route.page === "memory") return "#/memory";
  if (route.page === "skills") return "#/skills";
  if (route.page === "skill") return `#/skills/${encodeURIComponent(route.id)}`;
  if (route.page === "functions") return "#/functions";
  if (route.page === "function") return `#/functions/${encodeURIComponent(route.id)}`;
  if (route.page === "planned") return `#/${route.key}`;
  if (route.page === "types") return "#/types";
  if (route.page === "confirm" || route.page === "permissions" || route.page === "model" || route.page === "lineage") return `#/${route.page}`;
  if (route.page === "confirmgroup") return `#/confirm/group/${encodeURIComponent(route.dataset)}/${route.version}`;
  if (route.page === "relations") return route.map ? "#/relations?view=map" : route.list ? "#/relations?view=list" : "#/relations";
  if (route.page === "pipelines") return "#/pipelines";
  if (route.page === "pipelinenew") return `#/pipelines/new${datasetQuery(route)}`;
  if (route.page === "pipeline") {
    const base = `#/pipelines/${encodeURIComponent(route.name)}`;
    return route.view === "run" ? `${base}/runs/${route.run}` : route.view && route.view !== "edit" ? `${base}/${route.view}` : base;
  }
  if (route.page === "relationnew") return "#/relations/new";
  if (route.page === "relation") return `#/relations/${encodeURIComponent(route.id)}`;
  if (route.page === "relationedit") return `#/relations/${encodeURIComponent(route.id)}/edit`;
  if (route.page === "typenew") return `#/types/new${datasetQuery(route)}`;
  if (route.page === "typeedit") return `#/types/${encodeURIComponent(route.id)}/edit`;
  if (route.page === "type") {
    const query = [route.pageNo > 1 ? `p=${route.pageNo}` : "", route.q ? `q=${encodeURIComponent(route.q)}` : ""].filter(Boolean).join("&");
    return `#/types/${encodeURIComponent(route.id)}/${route.tab ?? "props"}${query ? `?${query}` : ""}`;
  }
  if (route.page === "object") return `#/types/${encodeURIComponent(route.id)}/objects/${route.n}`;
  if (route.page === "agentlink") return `#/agent-link/${encodeURIComponent(route.token)}`;
  if (route.page === "agents" || route.page === "boards") return `#/${route.page}`;
  if (route.page === "mcpservers") return "#/mcp-servers";
  if (route.page === "boardnew") return "#/boards/new";
  if (route.page === "board") return `#/boards/${route.id}`;
  if (route.page === "boardedit") return `#/boards/${route.id}/edit`;
  if (route.page === "apppages") return "#/pages";
  if (route.page === "apppagenew") return "#/pages/new";
  if (route.page === "apppage") return `#/pages/${route.id}`;
  if (route.page === "apppageedit") return `#/pages/${route.id}/edit`;
  if (route.page === "dataset") {
    const base = `#/datasets/${encodeURIComponent(route.name)}/${route.tab ?? "fields"}`;
    const query = [route.version ? `v=${route.version}` : "", route.pageNo > 1 ? `p=${route.pageNo}` : ""].filter(Boolean).join("&");
    return query ? `${base}?${query}` : base;
  }
  return "#/datasets";
}

// Pages not built yet: what each will do, in one line. The sidebar shows them in grey and they open a page saying exactly this.
export const PLANNED = {
};

const BUILT = { memory: "#/memory", home: "#/home", qa: "#/qa", tasks: "#/tasks", notices: "#/notices", audit: "#/audit", datasets: "#/datasets", documents: "#/documents", types: "#/types", relations: "#/relations", lineage: "#/lineage", agents: "#/agents", profiles: "#/profiles", skills: "#/skills", functions: "#/functions", mcpservers: "#/mcp-servers", boards: "#/boards", pages: "#/pages", watches: "#/watches", scheduled: "#/scheduled", reports: "#/reports", confirm: "#/confirm", needed: "#/needed", cases: "#/cases", questions: "#/questions", users: "#/users", settings: "#/settings", permissions: "#/permissions", model: "#/model", pipelines: "#/pipelines", sources: "#/sources", schedules: "#/schedules" };
const BUILDERS = ["confirm", "needed", "cases", "questions", "pipelines", "sources", "schedules", "agents", "profiles", "skills", "functions", "mcpservers"];   // in the sidebar of builders and admins only: a viewer has nothing to confirm, and a pipeline's steps and previews quote rows (the service refuses them to a viewer)
const ONLY_WITH = { notices: "notices" };
const SIGNED_IN = ["watches", "scheduled", "audit", "memory"];   // in the first group, which shows before anyone signs in: these wait for a person (every role may open them)
const UNLIMITED = ["needed", "cases"];   // worked out over every row and every type: not offered to a builder a type list, column rule or row rule limits (the service refuses them and says why)   // shown only when the person has one: 消息 once a notice has arrived (the top bar's bell and the address always reach it)
// label (and a group's label and hint) are getters: the words are read when drawn, in the language chosen then
const item = (key, icon) => ({ key, get label() { return t(`nav.${key}`); }, icon, href: BUILT[key] ?? `#/${key}`, built: key in BUILT, builders: BUILDERS.includes(key), unlimited: UNLIMITED.includes(key), signedIn: SIGNED_IN.includes(key), ...(ONLY_WITH[key] ? { onlyWith: ONLY_WITH[key] } : {}) });
const group = (key, icon, rest) => ({ key, get label() { return t(`nav.group.${key}`); }, icon, get hint() { return t(`nav.group.${key}.hint`); }, ...rest });

/** The sidebar, around the gate (docs/PRODUCT.md): the main line, then the definitions a person confirms (the review queue first, and lineage, which says why
 * one went back; for builders, the questions the definitions must answer), then the data they are built on, then the agents that answer from them. A group with a `label` folds and has a grey one-line `hint`;
 * `builders` items are for builders and admins. A viewer sees 首页, 助手, 看板, the definitions they may read (对象类型, 关系, 血缘) and 数据集. The task list is not
 * in the sidebar; every page stays reachable by its address. */
export const NAV = [
  { key: "main", items: [item("home", "home"), item("qa", "chat"), item("boards", "board"), item("pages", "apps"), item("watches", "eye"), item("scheduled", "clock"), item("reports", "tasks"), item("memory", "cube"), item("notices", "bell"), item("audit", "shield")] },
  group("objects", "cube", { items: [item("confirm", "check"), item("needed", "check-circle"), item("cases", "check"), item("questions", "check-circle"), item("types", "cube"), item("relations", "link"), item("lineage", "lineage")] }),
  group("data", "database", { items: [item("datasets", "table"), item("documents", "tasks"), item("sources", "plug"), item("pipelines", "pipeline"), item("schedules", "clock")] }),
  group("apps", "apps", { items: [item("profiles", "bot"), item("skills", "cube"), item("functions", "play"), item("agents", "plug"), item("mcpservers", "external")] }),
];

/** What only an admin sees. */
export const ADMIN_NAV = [group("settings", "settings", { items: [item("settings", "settings"), item("users", "users"), item("permissions", "shield"), item("model", "cube")] })];

const REVIEW = ["confirm", "needed", "cases", "questions"];   // what waits for a person to look at: in a workspace with no data yet, shown only once it holds something

/** The groups this person's role sees, in order, each with the items their role may open; a group left with none is not shown, and nobody signed in sees
 * the first group only. `has` says what the person has of the items shown only then ({notices: true} once a notice has arrived). While the workspace has no
 * dataset (`has.datasets === false`) the data group comes right after the main line and a review item shows only when `has` says it holds something
 * ({confirm: true}); once data exists, or while that is not known, the order is the one above. A group keeps its own words (the getters) underneath. */
export const navFor = (user, has = {}) => {
  const empty = has.datasets === false;
  const groups = empty ? [NAV[0], ...NAV.filter((g) => g.key === "data"), ...NAV.slice(1).filter((g) => g.key !== "data")] : NAV;
  return [...groups, ...(isAdmin(user) ? ADMIN_NAV : [])]
    .filter((g) => !g.label || user)
    .map((g) => {
      const items = g.items.filter((i) => (!i.signedIn || user) && (!i.builders || canBuild(user)) && (!i.unlimited || !user?.limited) && (!i.onlyWith || has[i.onlyWith])
        && (!empty || !REVIEW.includes(i.key) || has[i.key]));
      return items.length === g.items.length ? g : { __proto__: g, items };
    })
    .filter((g) => g.items.length);
};

/** Every page the app draws, once: the sidebar item it lives under (null: none) and the role it needs (none: anyone signed in). A new page is one entry here
 * and one view in Shell.jsx; routeModel.test.js fails when the two differ or an address opens a page that is not here. The service checks roles again. */
export const PAGES = {
  home: { nav: "home" },
  qa: { nav: "qa" },
  tasks: { nav: null, role: "builder" },   // the task list quotes keys and values: the service gives it to builders only. Not in the sidebar; its address stays
  notices: { nav: "notices" },
  audit: { nav: "audit" },   // a viewer reads their own lines, a builder those about what they may open, an admin every line and the chain check (the service decides)
  memory: { nav: "memory" },   // every signed-in person has their own switch and reads the confirmed notes they may; deciding is a builder's (the service decides)
  reports: { nav: "reports" },   // a reader opens the published templates and runs them on their own data; making one is a builder's (the service decides)
  scheduled: { nav: "scheduled" },   // a person's own scheduled questions and boards; making one needs the right to edit it (the service decides)
  watches: { nav: "watches" }, watch: { nav: "watches" },   // a viewer lists and subscribes; making and changing a watch is a builder's (the service decides)
  datasets: { nav: "datasets" }, dataset: { nav: "datasets" },
  documents: { nav: "documents" }, document: { nav: "documents" },   // a viewer reads the confirmed ones not kept for builders; uploading and confirming are a builder's (the service decides)
  pipelines: { nav: "pipelines", role: "builder" }, pipelinenew: { nav: "pipelines", role: "builder" }, pipeline: { nav: "pipelines", role: "builder" },
  sources: { nav: "sources", role: "builder" }, source: { nav: "sources", role: "builder" },
  schedules: { nav: "schedules", role: "builder" },
  types: { nav: "types" }, type: { nav: "types" }, typenew: { nav: "types", role: "builder" }, typeedit: { nav: "types", role: "builder" }, object: { nav: "types" },
  relations: { nav: "relations" }, relation: { nav: "relations" }, relationnew: { nav: "relations", role: "builder" }, relationedit: { nav: "relations", role: "builder" },
  confirm: { nav: "confirm", role: "builder" }, confirmgroup: { nav: "confirm", role: "builder" },
  needed: { nav: "needed", role: "builder" },   // the list and its results are worked out over every row: the service refuses viewers and builders a rule limits
  cases: { nav: "cases", role: "builder" },
  questions: { nav: "questions", role: "builder" },   // ruling is a builder's; the service shows each only the questions on items they may see   // the case check reads every type and every row: the service refuses viewers and builders a rule limits
  agents: { nav: "agents", role: "builder" },
  profiles: { nav: "profiles", role: "builder" },
  skills: { nav: "skills", role: "builder" }, skill: { nav: "skills", role: "builder" },   // a builder writes and confirms library skills; a personal one is its owner's
  functions: { nav: "functions", role: "builder" }, function: { nav: "functions", role: "builder" },   // a builder writes, tries and publishes (the service decides who may edit and publish); a viewer's way to run a published one is the API
  mcpservers: { nav: "mcpservers", role: "builder" },   // a builder reads the servers and their tools (no connection details); an admin adds, changes, tests and deletes them (the service decides)   // proposing, confirming and the test chat are a builder's; a viewer picks a confirmed agent in the assistant
  agentlink: { nav: "qa" },   // a shared agent's link: anyone signed in opens it; the service answers only the people it names
  boards: { nav: "boards" }, board: { nav: "boards" }, boardnew: { nav: "boards", role: "builder" }, boardedit: { nav: "boards", role: "builder" },
  apppages: { nav: "pages" }, apppage: { nav: "pages" }, apppagenew: { nav: "pages", role: "builder" }, apppageedit: { nav: "pages", role: "builder" },   // a viewer opens the pages published to them; composing is a builder's
  lineage: { nav: "lineage" },
  settings: { nav: "settings", role: "admin" }, users: { nav: "users", role: "admin" }, permissions: { nav: "permissions", role: "admin" }, model: { nav: "model", role: "admin" },
  account: { nav: null },
  planned: { nav: null },   // a page not built yet lives under its own key (navKeyOf)
};

/** Whether this person may open the page (the table's role); a page not in the table is not found, which the shell says. */
export const mayOpen = (page, user) => {
  const role = PAGES[page]?.role;
  return role === "admin" ? isAdmin(user) : role === "builder" ? canBuild(user) : true;
};

/** Which navigation item a route lives under. */
export const navKeyOf = (route) => (route.page === "planned" ? route.key : route.page in PAGES ? PAGES[route.page].nav : route.page);

/** The sidebar's word for the page a route lives under ("" when it has none). */
export const navLabelOf = (route) => [...NAV, ...ADMIN_NAV].flatMap((g) => g.items).find((i) => i.key === navKeyOf(route))?.label ?? "";

/** The schedule form's drawer for a route: open (for the schedule being made) on a make route, closed on the list and on one schedule's history. */
export const scheduleDrawerFor = (route) => (route?.make ? "new" : null);
