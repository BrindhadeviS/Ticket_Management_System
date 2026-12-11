import pool from "../../config/db.js";
import * as ticketService from "../tickets/ticket.service.js";

export class ContextAccessError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

const TYPO_EXACT_MAP = {
  priorty: "priority",
  proirity: "priority",
  pirority: "priority",
  prioriy: "priority",
  priorties: "priorities",
  critcal: "critical",
  crtical: "critical",
  critial: "critical",
  medum: "medium",
  meidum: "medium",
  mediam: "medium",
  categry: "category",
  catgory: "category",
  categroy: "category",
  catagory: "category",
  categries: "categories",
  catgories: "categories",
  subcatgory: "subcategory",
  subcategry: "subcategory",
  subcatagory: "subcategory",
  subcategries: "subcategories",
  departmnt: "department",
  departemnt: "department",
  deparment: "department",
  deptmnt: "department",
  empoyee: "employee",
  employe: "employee",
  emplyee: "employee",
  employess: "employees",
  empoyees: "employees",
  employes: "employees",
  emplyees: "employees",
  employs: "employees",
  memebers: "members",
  mebers: "members",
  membrs: "members",
  memeber: "member",
  meber: "member",
  tickt: "ticket",
  tiket: "ticket",
  tickts: "tickets",
  tikets: "tickets",
  ticktes: "tickets",
  pendng: "pending",
  pnding: "pending",
  aproval: "approval",
  approvl: "approval",
  resoved: "resolved",
  resolv: "resolved",
  rejeted: "rejected",
  rejectd: "rejected",
  activ: "active",
  recnt: "recent",
  recntly: "recently",
  remaning: "remaining",
  remaing: "remaining",
  notifictions: "notifications",
  notifcations: "notifications",
  summry: "summary",
  sumary: "summary",
  summarze: "summarize",
  sumarize: "summarize",
  clarifiction: "clarification",
  clarifcation: "clarification",
  webcame: "webcam",
  webcm: "webcam",
  keybord: "keyboard",
  keybard: "keyboard",
  keyborad: "keyboard",
  laptp: "laptop",
  labtop: "laptop",
  lapotp: "laptop",
  printr: "printer",
  pritner: "printer",
  pasword: "password",
  passwrd: "password",
  paswrd: "password",
  netwrok: "network",
  netwrk: "network",
  netowrk: "network",
  sofware: "software",
  softwre: "software",
  sftware: "software",
  hardwre: "hardware",
  hrdware: "hardware",
  facilties: "facilities",
  facilites: "facilities",
  acounts: "accounts",
  accunts: "accounts",
  finace: "finance",
  fiannce: "finance",
  internshp: "internship",
  intership: "internship",
  duraton: "duration",
  durtaion: "duration",
  botleneck: "bottleneck",
  bottlneck: "bottleneck",
  insigth: "insight",
  insght: "insight",
  insigt: "insight",
  insigths: "insights",
  insghts: "insights",
  repeted: "repeated",
  repaeted: "repeated",
  recuring: "recurring",
  recurrng: "recurring",
  asigned: "assigned",
  assignd: "assigned",
  asignee: "assignee",
  assigne: "assignee",
  reqester: "requester",
  requestr: "requester",
  attachement: "attachment",
  atachment: "attachment",
  attchment: "attachment",
  desciption: "description",
  descripton: "description",
  discription: "description",
  manger: "manager",
  managr: "manager",
  aprover: "approver",
  apprver: "approver",
  suport: "support",
  supprt: "support",
  staus: "status",
  statu: "status",
  detials: "details",
  deatils: "details",
  urget: "urgent",
  urgnt: "urgent",
  disply: "display",
  dispaly: "display",
  craete: "create",
  creat: "create",
  crate: "create",
  submt: "submit",
  sbmit: "submit",
  chagne: "change",
  chnge: "change",
  updat: "update",
  updte: "update",
  rmove: "remove",
  remve: "remove",
};

const TYPO_DOMAIN_VOCAB = [
  "priority",
  "priorities",
  "critical",
  "medium",
  "category",
  "categories",
  "subcategory",
  "subcategories",
  "department",
  "departments",
  "employee",
  "employees",
  "member",
  "members",
  "ticket",
  "tickets",
  "pending",
  "approval",
  "resolved",
  "rejected",
  "active",
  "clarification",
  "recent",
  "recently",
  "remaining",
  "notifications",
  "summary",
  "summarize",
  "breakdown",
];

const editDistanceWithin = (a, b, maxDist) => {
  if (Math.abs(a.length - b.length) > maxDist) return false;
  const dp = Array.from({ length: b.length + 1 }, (_, j) => j);
  for (let i = 1; i <= a.length; i += 1) {
    let prev = dp[0];
    dp[0] = i;
    let rowMin = dp[0];
    for (let j = 1; j <= b.length; j += 1) {
      const temp = dp[j];
      dp[j] =
        a[i - 1] === b[j - 1]
          ? prev
          : 1 + Math.min(prev, dp[j], dp[j - 1]);
      prev = temp;
      if (dp[j] < rowMin) rowMin = dp[j];
    }
    if (rowMin > maxDist) return false;
  }
  return dp[b.length] <= maxDist;
};

const TYPO_SAFE_WORDS = new Set([
  "approver",
  "approvers",
  "manager",
  "managers",
  "support",
  "creator",
  "created",
  "assigned",
  "assignee",
  "status",
  "statuses",
  "requester",
  "detail",
  "details",
  "overview",
  "dashboard",
  "report",
  "reports",
  "account",
  "accounts",
  "access",
  "laptop",
  "printer",
  "server",
  "issues",
  "request",
  "requests",
  "change",
  "update",
  "create",
  "submit",
  "cancel",
  "delete",
  "explain",
  "insight",
  "insights",
  "trends",
  "bottleneck",
  "repeated",
  "medium",
  "critical",
  "high",
  "low",
]);

export const normalizeTypoKeywords = (text = "") => {
  const str = String(text || "");
  if (!str) return "";
  return str.replace(/\b[A-Za-z]{4,20}\b/g, (word) => {
    const low = word.toLowerCase();
    if (TYPO_EXACT_MAP[low]) return TYPO_EXACT_MAP[low];
    if (TYPO_DOMAIN_VOCAB.includes(low) || TYPO_SAFE_WORDS.has(low)) return word;
    if (low.length < 6) return word;
    let best = null;
    for (const target of TYPO_DOMAIN_VOCAB) {
      if (target[0] !== low[0]) continue;
      if (editDistanceWithin(low, target, 1)) {
        best = target;
        break;
      }
    }
    return best || word;
  });
};

export const formatDurationFromHours = (hours) => {
  const totalMinutes = Math.max(0, Math.round(Number(hours || 0) * 60));
  const days = Math.floor(totalMinutes / (24 * 60));
  const remAfterDays = totalMinutes % (24 * 60);
  const hrs = Math.floor(remAfterDays / 60);
  const mins = remAfterDays % 60;
  const parts = [];
  if (days > 0) parts.push(`${days}d`);
  if (hrs > 0 || days > 0) parts.push(`${hrs}h`);
  parts.push(`${mins}m`);
  return parts.join(" ");
};

const compactTicket = (t) => ({
  id: String(t.id),
  title: String(t.title || "").replace(/\s+/g, " ").trim().slice(0, 255),
  category: String(t.category || "Others"),
  sub_category: t.sub_category || null,
  item: t.item || null,
  priority: String(t.priority || "Medium"),
  status: String(t.status || "Open"),
  creator_dept: t.creator_dept || t.byDept || null,
  requester: t.created_by_name || t.byName || t.requester || null,
  assignee_name: t.assignee_name || null,
  created_at: t.created_at || null,
});

const matchesDepartmentLabel = (textLow, dept) => {
  const low = String(textLow || "").toLowerCase();
  const dLow = String(dept || "").trim().toLowerCase();
  if (!low || !dLow) return false;
  const escFull = dLow.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  if (new RegExp(`\\b${escFull}\\b`, "i").test(low)) return true;
  // Never match common English stop-word "it" alone for multi-word departments like "IT Infrastructure"
  const STOP_DEPT_TOKENS = new Set(["it", "in", "on", "of", "to", "by", "or", "and", "the", "team", "department", "dept"]);
  const tokens = dLow
    .split(/[\s&/-]+/)
    .filter((w) => w.length >= 4 && !STOP_DEPT_TOKENS.has(w));
  return tokens.some((tok) => {
    const esc = tok.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return new RegExp(`\\b${esc}\\b`, "i").test(low);
  });
};

const normalizeCatalogPhrase = (s) =>
  String(s || "")
    .toLowerCase()
    .replace(/\bwi[\s-]+fi\b/g, "wifi")
    .replace(/\be[\s-]+mail\b/g, "email")
    .replace(/\s+/g, " ")
    .trim();

const matchesCatalogLabel = (textLow, label, skipTokens = new Set()) => {
  const normText = normalizeCatalogPhrase(textLow);
  const normLabel = normalizeCatalogPhrase(label);
  if (!normText || !normLabel) return false;
  if (normText.includes(normLabel)) return true;

  // Split slash/ampersand alternatives (e.g., "Keyboard / Mouse", "Laptops & Desktops")
  const parts = normLabel
    .split(/\s*(?:\/|&|\band\b)\s*/i)
    .map((p) => p.trim())
    .filter(Boolean);

  for (const part of parts) {
    const tokens = part.split(/[^a-z0-9]+/).filter((w) => w.length >= 2);
    if (tokens.length === 0) continue;
    const hasDistinct = tokens.some((tok) => !skipTokens.has(tok) && !skipTokens.has(tok.replace(/s$/, "")));
    if (!hasDistinct) continue;
    const allMatch = tokens.every((tok) => {
      const stem = tok.length >= 4 && tok.endsWith("s") ? tok.slice(0, -1) : tok;
      const escaped = stem.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      return new RegExp(`\\b${escaped}s?\\b`, "i").test(normText);
    });
    if (allMatch) return true;
  }
  return false;
};

const computePriorityCounts = (list) => {
  const counts = {};
  for (const level of ["Critical", "High", "Medium", "Low"]) {
    const n = list.filter((t) => (t.priority || "Medium") === level).length;
    if (n > 0) counts[level] = n;
  }
  return counts;
};

const computeStatusCounts = (list) => {
  const counts = {};
  for (const t of list) {
    const st = t.status || "Open";
    counts[st] = (counts[st] || 0) + 1;
  }
  return counts;
};

const computeDepartmentCounts = (list) => {
  const counts = {};
  for (const t of list) {
    const dept = t.department || t.creator_dept || t.byDept;
    if (!dept) continue;
    counts[dept] = (counts[dept] || 0) + 1;
  }
  return counts;
};

const computeCategoryCounts = (list) => {
  const counts = {};
  for (const t of list) {
    const cat = t.category;
    if (!cat) continue;
    counts[cat] = (counts[cat] || 0) + 1;
  }
  return counts;
};

const extractHistoryActor = (ticket, actions = [], targetStatuses = []) => {
  if (!Array.isArray(ticket?.history)) return null;
  for (let i = ticket.history.length - 1; i >= 0; i -= 1) {
    const entry = ticket.history[i];
    if (!entry || typeof entry !== "object") continue;
    const action = String(entry.action || "").toLowerCase();
    const to = String(entry.to || "").toLowerCase();
    const matchesAction = actions.some((a) => action === a);
    const matchesStatus = targetStatuses.some((s) => to === s);
    if (!matchesAction && !matchesStatus) continue;
    const actor = String(entry.byName || entry.actorName || entry.name || "").trim();
    if (actor) return actor;
  }
  return null;
};

const computeNamedFieldCounts = (list, getter) => {
  const counts = {};
  for (const t of list) {
    const key = getter(t);
    if (!key) continue;
    const label = String(key).trim();
    if (!label) continue;
    counts[label] = (counts[label] || 0) + 1;
  }
  return counts;
};

const computeResolverStats = (list) => {
  const byResolver = {};
  let resolvedWithoutHistory = 0;
  for (const t of list) {
    const isResolved = String(t.status || "").toLowerCase() === "resolved";
    const resolver = extractHistoryActor(t, ["resolve"], ["resolved"]);
    if (resolver) {
      byResolver[resolver] = (byResolver[resolver] || 0) + 1;
    } else if (isResolved) {
      resolvedWithoutHistory += 1;
    }
  }
  return { byResolver, resolvedWithoutHistory };
};

const extractApprovedByActor = (ticket) => {
  if (Array.isArray(ticket?.history)) {
    for (let i = ticket.history.length - 1; i >= 0; i -= 1) {
      const entry = ticket.history[i];
      if (!entry || typeof entry !== "object") continue;
      const action = String(entry.action || "").toLowerCase();
      const from = String(entry.from || "").toLowerCase();
      const to = String(entry.to || "").toLowerCase();
      const note = String(entry.note || "").toLowerCase();
      if (
        action === "approve" ||
        (from === "pending approval" && to === "open" && note.startsWith("approved by"))
      ) {
        const actor = String(entry.byName || entry.actorName || entry.name || "").trim();
        if (actor) return actor;
      }
    }
  }
  return null;
};

const buildExtendedGroupMetrics = (list) => {
  const { byResolver, resolvedWithoutHistory } = computeResolverStats(list);
  return {
    by_creator: computeNamedFieldCounts(list, (t) => t.created_by_name || t.byName),
    by_approver: computeNamedFieldCounts(list, (t) => t.approver_name),
    by_actual_approver: computeNamedFieldCounts(list, (t) => extractApprovedByActor(t)),
    by_support_member: computeNamedFieldCounts(list, (t) => t.assignee_name),
    by_resolver: byResolver,
    by_rejector: computeNamedFieldCounts(list, (t) =>
      extractHistoryActor(t, ["reject"], ["rejected"]),
    ),
    resolved_without_history: resolvedWithoutHistory,
  };
};

const buildMyDashboardMetrics = (role, myTickets) => {
  const activeCount = myTickets.filter((t) => !["Resolved", "Rejected"].includes(t.status)).length;
  const resolvedCount = myTickets.filter((t) => t.status === "Resolved").length;
  const rejectedCount = myTickets.filter((t) => t.status === "Rejected").length;

  return {
    total_tickets: myTickets.length,
    active_tickets: activeCount,
    ...(resolvedCount > 0 ? { resolved_tickets: resolvedCount } : {}),
    ...(rejectedCount > 0 ? { rejected_tickets: rejectedCount } : {}),
    by_priority: computePriorityCounts(myTickets),
    by_status: computeStatusCounts(myTickets),
    by_category: computeCategoryCounts(myTickets),
    by_department: computeDepartmentCounts(myTickets),
    ...buildExtendedGroupMetrics(myTickets),
  };
};

const isGenuineFollowUpText = (text = "") => {
  const trimmed = String(text || "").trim();
  if (!trimmed) return false;
  if (
    /^(?:what\s+about|how\s+about|and\s+(?:for|in|by|with|what\s+about)?|only\b|now\s+(?:for|show)|instead|also|just|but\b|exclud(?:e|ing)|without\b|remove\s+(?:the\s+)?|clear\s+(?:the\s+)?|filter\s+by|narrow\s+(?:to|down)|among\s+(?:them|those)|from\s+(?:them|those)|of\s+(?:them|those)|which\s+ones?)\b/i.test(
      trimmed,
    )
  ) {
    return true;
  }
  // Short elliptical refinement (e.g. "in Finance?", "assigned to David", "pending approval")
  const startsWithIndependentOpener =
    /^(?:show|list|find|get|display|give|which|what|who|how\s+many|count|summarize|summary|overview|compare|rank)\b/i.test(
      trimmed,
    );
  return !startsWithIndependentOpener && trimmed.split(/\s+/).length <= 5;
};

export const extractFiltersFromText = (
  text,
  availableCategories = [],
  availableDepartments = [],
  availableSubCategories = [],
  availableItems = [],
) => {
  const raw = normalizeTypoKeywords(String(text || ""));
  const fullLow = raw.toLowerCase();
  const patch = {};

  // Split exclusion clause (e.g., "excluding Resolved and Rejected", "except High priority", "without Engineering")
  const exclMatch = fullLow.match(
    /\b(?:excluding|exclude|except(?:\s+for)?|other\s+than|but\s+not|without|not\s+including)\b(.*)$/i,
  );
  const low = exclMatch ? fullLow.slice(0, exclMatch.index).trim() : fullLow;
  const excludeLow = exclMatch ? String(exclMatch[1] || "").trim() : "";

  if (excludeLow) {
    const exPriorities = new Set();
    if (/\bcritical\b/.test(excludeLow)) exPriorities.add("Critical");
    if (/\bhigh(?:\s*-\s*|\s+)priority\b|\bhigh\b/.test(excludeLow)) exPriorities.add("High");
    if (/\bmedium(?:\s*-\s*|\s+)priority\b|\bmedium\b/.test(excludeLow)) exPriorities.add("Medium");
    if (/\blow(?:\s*-\s*|\s+)priority\b|\blow\b/.test(excludeLow)) exPriorities.add("Low");
    if (exPriorities.size > 0) patch.exclude_priorities = [...exPriorities];

    const exStatuses = new Set();
    if (/\b(?:pending|awaiting|waiting(?:\s+for)?)\s+approval\b/.test(excludeLow)) exStatuses.add("Pending Approval");
    if (/\bclarification(?:\s+needed)?\b/.test(excludeLow)) exStatuses.add("Clarification Needed");
    if (/\bin\s+progress\b/.test(excludeLow)) exStatuses.add("In Progress");
    if (/\bopen\b/.test(excludeLow)) exStatuses.add("Open");
    if (/\bresolved\b/.test(excludeLow)) exStatuses.add("Resolved");
    if (/\brejected\b/.test(excludeLow)) exStatuses.add("Rejected");
    if (exStatuses.size > 0) patch.exclude_statuses = [...exStatuses];

    const exCats = availableCategories.filter((cat) => {
      const cLow = cat.toLowerCase();
      if (excludeLow.includes(cLow)) return true;
      const firstWord = cLow.split(/[\s&]+/)[0];
      return firstWord && firstWord.length >= 3 && new RegExp(`\\b${firstWord}\\b`, "i").test(excludeLow);
    });
    if (exCats.length > 0) patch.exclude_categories = exCats;

    const exSubs = availableSubCategories.filter((sub) => matchesCatalogLabel(excludeLow, sub));
    if (exSubs.length > 0) patch.exclude_sub_categories = exSubs;

    const exDepts = availableDepartments.filter((dept) => matchesDepartmentLabel(excludeLow, dept));
    if (exDepts.length > 0) patch.exclude_departments = exDepts;

    const exIds = [...excludeLow.matchAll(/\b(tkt-\d+)\b/gi)].map((m) => m[1].toUpperCase());
    if (exIds.length > 0) patch.exclude_ticket_ids = [...new Set(exIds)];

    const exItems = availableItems.filter((it) => matchesCatalogLabel(excludeLow, it));
    if (exItems.length > 0) patch.exclude_items = exItems;
  }

  const isFollowUpRefinement = isGenuineFollowUpText(raw);

  const isStandaloneAggregateOrSummary =
    !isFollowUpRefinement &&
    (/\b(?:which|what)\s+(?:department|dept|category|priority|status|employee|employees|user|creator|approver|support(?:\s+team)?(?:\s+member)?|group)\b.*\b(?:most|least|highest|lowest|fewest|largest|smallest|biggest|resolved|created|raised|submitted|approved|rejected|has|have|with)\b/i.test(
      low,
    ) ||
      /\bwho\s+(?:resolved|created|raised|submitted|approved|rejected|handled|has|have)\b/i.test(
        low,
      ) ||
      /\bapproval\s+(?:trends?|patterns?|stats|statistics|summary|overview|metrics|rate|breakdown)\b|\bapproved\s+(?:vs|and)\s+rejected\b/i.test(
        low,
      ) ||
      /\b(?:compare|ranking|rank|summarize|summary|overview|statistics|stats|dashboard\s+summary|breakdown|by\s+(?:priority|priorities|status|statuses|category|categories|department|departments|dept|depts)|group(?:\s+tickets)?\s+by|tickets?\s+per|counts?\s+(?:for\s+each|by|per|of\s+each))\b/i.test(
        low,
      ));

  const isStandaloneSearchOpener =
    !isFollowUpRefinement &&
    (/^(?:show|list|find|get|display|give\s+me|which\s+tickets?|what\s+tickets?|how\s+many\b|count\s+of\b)\b/i.test(
      low.trim(),
    ) ||
      /\bwhat\s+is\s+(?:the\s+)?(?:total\s+)?(?:number\s+of|count\s+of|ticket\s+count)\b/i.test(low));

  if (
    /\b(clear|reset)\s+(?:all\s+)?filters?\b/i.test(low) ||
    /\ball\s+(?:the\s+)?(?:[\w,\s-]{0,40}\s+)?tickets?\b/i.test(low) ||
    isStandaloneAggregateOrSummary ||
    isStandaloneSearchOpener
  ) {
    patch.resetUnspecified = true;
  }

  // Explicit single-dimension removal in follow-ups (e.g., "remove priority filter", "without status")
  if (/\b(?:remove|clear|without|drop)\s+(?:the\s+)?priorit(?:y|ies)(?:\s+filter)?\b/i.test(low)) {
    patch.priorities = null;
  }
  if (/\b(?:remove|clear|without|drop)\s+(?:the\s+)?status(?:es)?(?:\s+filter)?\b/i.test(low)) {
    patch.statuses = null;
  }
  if (/\b(?:remove|clear|without|drop)\s+(?:the\s+)?categor(?:y|ies)(?:\s+filter)?\b/i.test(low)) {
    patch.category = null;
  }
  if (/\b(?:remove|clear|without|drop)\s+(?:the\s+)?sub[\s-]*categor(?:y|ies)(?:\s+filter)?\b/i.test(low)) {
    patch.sub_category = null;
  }
  if (/\b(?:remove|clear|without|drop)\s+(?:the\s+)?departments?(?:\s+filter)?\b/i.test(low)) {
    patch.department = null;
  }
  if (/\b(?:remove|clear|without|drop)\s+(?:the\s+)?(?:date|time)(?:\s+filter)?\b/i.test(low)) {
    patch.dateRange = null;
  }
  if (/\b(?:remove|clear|without|drop)\s+(?:the\s+)?(?:requester|creator)(?:\s+filter)?\b/i.test(low)) {
    patch.requester = null;
  }
  if (/\b(?:remove|clear|without|drop)\s+(?:the\s+)?assign(?:ee|ed)(?:\s+filter)?\b/i.test(low)) {
    patch.assignee = null;
  }

  // Priority extraction
  const priorities = new Set();
  if (/\bcritical\b/.test(low)) priorities.add("Critical");
  if (/\bhigh(?:\s*-\s*|\s+)priority\b|\bhigh\b/.test(low)) priorities.add("High");
  if (/\bmedium(?:\s*-\s*|\s+)priority\b|\bmedium\b/.test(low)) priorities.add("Medium");
  if (/\blow(?:\s*-\s*|\s+)priority\b|\blow\b/.test(low)) priorities.add("Low");
  if (/\burgent\b/.test(low)) {
    priorities.add("Critical");
    priorities.add("High");
  }
  if (/\ball\s+priorit(?:y|ies)\b|\bany\s+priority\b/.test(low)) {
    patch.priorities = null;
  } else if (priorities.size > 0) {
    patch.priorities = [...priorities];
  }

  // Status extraction
  const statuses = new Set();
  if (/\b(?:pending|awaiting|waiting(?:\s+for)?)\s+approval\b/.test(low)) {
    statuses.add("Pending Approval");
  }
  if (/\bclarification(?:\s+needed)?\b/.test(low)) {
    statuses.add("Clarification Needed");
  }
  if (/\bin\s+progress\b/.test(low)) {
    statuses.add("In Progress");
  }
  if (/\bopen\b/.test(low)) {
    statuses.add("Open");
  }
  if (/\bresolved\b/.test(low)) {
    statuses.add("Resolved");
  }
  if (/\brejected\b/.test(low)) {
    statuses.add("Rejected");
  }
  if (statuses.size > 0) {
    patch.statuses = [...statuses];
  } else if (/\bactive\b/.test(low)) {
    patch.statuses = ["Pending Approval", "Clarification Needed", "Open", "In Progress", "Pending"];
  } else if (/\ball\s+status(?:es)?\b|\bany\s+status\b/.test(low)) {
    patch.statuses = null;
  }

  // Category extraction (against actual categories in authorized dataset)
  if (/\ball\s+categor(?:y|ies)\b|\bany\s+category\b/.test(low)) {
    patch.category = null;
  } else {
    const matchedCategory = availableCategories.find((cat) => {
      const cLow = cat.toLowerCase();
      if (low.includes(cLow)) return true;
      const firstWord = cLow.split(/[\s&]+/)[0];
      return firstWord && firstWord.length >= 3 && new RegExp(`\\b${firstWord}\\b`, "i").test(low);
    });
    if (matchedCategory) {
      patch.category = matchedCategory;
    }
  }

  // Subcategory extraction (against actual subcategories in authorized dataset)
  if (/\ball\s+sub[\s-]*categor(?:y|ies)\b|\bany\s+sub[\s-]*category\b/.test(low)) {
    patch.sub_category = null;
  } else {
    const catTokens = new Set(
      normalizeCatalogPhrase(patch.category || "")
        .split(/[^a-z0-9]+/)
        .filter((w) => w.length >= 2),
    );
    const matchedSub = availableSubCategories.find((sub) =>
      matchesCatalogLabel(low, sub, catTokens),
    );
    if (matchedSub) {
      patch.sub_category = matchedSub;
    }
  }

  // Item extraction (against actual items in authorized dataset)
  if (/\ball\s+items?\b|\bany\s+item\b/.test(low)) {
    patch.item = null;
  } else {
    const catSubTokens = new Set(
      normalizeCatalogPhrase(`${patch.category || ""} ${patch.sub_category || ""}`)
        .split(/[^a-z0-9]+/)
        .filter((w) => w.length >= 2),
    );
    const matchedItem = availableItems.find((it) =>
      matchesCatalogLabel(low, it, catSubTokens),
    );
    if (matchedItem) {
      patch.item = matchedItem;
    }
  }

  // Department extraction (against actual departments in authorized dataset, or explicit "in/from <dept>")
  if (/\ball\s+departments?\b|\bany\s+department\b/.test(low)) {
    patch.department = null;
  } else {
    const matchedDept = availableDepartments.find((dept) => matchesDepartmentLabel(low, dept));
    if (matchedDept) {
      patch.department = matchedDept;
    } else {
      const cleanedForDept = text.replace(/\bin\s+progress\b/gi, "");
      const explicitDeptMatch = cleanedForDept.match(/\b(?:in|from)\s+([A-Za-z][A-Za-z\s&]{1,30})[?.!]*$/i);
      if (explicitDeptMatch && explicitDeptMatch[1]) {
        const candidate = explicitDeptMatch[1].trim();
        const matchesSelectedCategory =
          patch.category &&
          (candidate.toLowerCase() === patch.category.toLowerCase() ||
            patch.category.toLowerCase().includes(candidate.toLowerCase()));
        if (
          !matchesSelectedCategory &&
          !/^(?:the\s+)?(?:tickets?|pool|queue|all|progress(?:\s+tickets?)?|it|them|this|that|detail|details|total|summary)$/i.test(candidate)
        ) {
          patch.department = candidate;
        }
      }
    }
  }

  // Disambiguate when the same name matches both a Category and a Department (e.g., "Finance")
  if (
    patch.category &&
    patch.department &&
    patch.category.toLowerCase() === patch.department.toLowerCase()
  ) {
    const overlapName = patch.category;
    const explicitCat = /\bcategor(?:y|ies)\b/i.test(low);
    const explicitDept =
      /\b(?:department|dept)\b/i.test(low) ||
      new RegExp(`\\b(?:in|from)\\s+${overlapName.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "i").test(low);
    if (explicitCat && !explicitDept) {
      patch.department = null;
    } else if (explicitDept && !explicitCat) {
      patch.category = null;
    } else if (!explicitCat && !explicitDept) {
      patch.department = null;
      patch.ambiguous_cat_dept = overlapName;
    }
  }

  // Date range extraction
  if (/\bany\s+date\b|\ball\s+dates\b|\ball\s+time\b/.test(low)) {
    patch.dateRange = null;
  } else {
    const todayStart = new Date();
    todayStart.setHours(0, 0, 0, 0);
    if (/\btoday\b/.test(low)) {
      const end = new Date(todayStart);
      end.setHours(23, 59, 59, 999);
      patch.dateRange = { from: todayStart.toISOString(), to: end.toISOString() };
    } else if (/\byesterday\b/.test(low)) {
      const start = new Date(todayStart);
      start.setDate(start.getDate() - 1);
      const end = new Date(start);
      end.setHours(23, 59, 59, 999);
      patch.dateRange = { from: start.toISOString(), to: end.toISOString() };
    } else {
      const daysMatch = low.match(/\b(?:last|past)\s+(\d{1,3})\s+days?\b/);
      if (daysMatch) {
        const n = Math.max(1, parseInt(daysMatch[1], 10));
        const start = new Date(todayStart);
        start.setDate(start.getDate() - (n - 1));
        patch.dateRange = { from: start.toISOString(), to: new Date().toISOString() };
      } else if (/\bthis\s+week\b/.test(low)) {
        // Current calendar week (Monday 00:00:00 local time to now)
        const day = todayStart.getDay();
        const diffToMon = (day + 6) % 7;
        const start = new Date(todayStart);
        start.setDate(todayStart.getDate() - diffToMon);
        patch.dateRange = { from: start.toISOString(), to: new Date().toISOString(), label: "this week" };
      } else if (/\bthis\s+month\b/.test(low)) {
        const start = new Date(todayStart.getFullYear(), todayStart.getMonth(), 1);
        patch.dateRange = { from: start.toISOString(), to: new Date().toISOString() };
      } else {
        const ddmmyyyy = raw.match(/\b(\d{2})-(\d{2})-(\d{4})\b/);
        const yyyymmdd = raw.match(/\b(\d{4})-(\d{2})-(\d{2})\b/);
        if (ddmmyyyy) {
          const d = new Date(`${ddmmyyyy[3]}-${ddmmyyyy[2]}-${ddmmyyyy[1]}T00:00:00`);
          if (!Number.isNaN(d.getTime())) {
            const end = new Date(d);
            end.setHours(23, 59, 59, 999);
            patch.dateRange = { from: d.toISOString(), to: end.toISOString() };
          }
        } else if (yyyymmdd) {
          const d = new Date(`${yyyymmdd[1]}-${yyyymmdd[2]}-${yyyymmdd[3]}T00:00:00`);
          if (!Number.isNaN(d.getTime())) {
            const end = new Date(d);
            end.setHours(23, 59, 59, 999);
            patch.dateRange = { from: d.toISOString(), to: end.toISOString() };
          }
        }
      }
    }
  }

  // Requester extraction ("created/raised/submitted/requested by <Name>", "tickets by/from <Name>", "<Name>'s tickets")
  if (/\bany\s+(?:requester|creator)\b|\ball\s+(?:requesters|creators)\b/.test(low)) {
    patch.requester = null;
  } else {
    const reqMatch =
      raw.match(
        /\b(?:created|raised|submitted|requested)\s+by\s+([A-Za-z][A-Za-z.\s]{1,40}?)(?=\s+(?:in|with|on|for|assigned|and|or|excluding|except|without|today|yesterday|this\s+(?:week|month)|(?:last|past)\s+\d+\s+days?)\b|[?.!,]|$)/i,
      ) ||
      raw.match(
        /\btickets?\s+(?:by|from)\s+([A-Za-z][A-Za-z.\s]{1,40}?)(?=\s+(?:in|with|on|for|assigned|and|or|excluding|except|without|today|yesterday|this\s+(?:week|month)|(?:last|past)\s+\d+\s+days?)\b|[?.!,]|$)/i,
      ) ||
      raw.match(/\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)'s\s+tickets?\b/);
    if (reqMatch && reqMatch[1]) {
      const candidate = reqMatch[1].trim();
      const candLow = candidate.toLowerCase();
      const isDeptOrCat =
        availableDepartments.some((d) => d.toLowerCase() === candLow) ||
        availableCategories.some((c) => c.toLowerCase() === candLow);
      if (!isDeptOrCat && !/^(?:me|my|all|anyone|someone|staff|employees?|users?|support|admin|approver)$/i.test(candidate)) {
        patch.requester = candidate;
      }
    }
  }

  // Topic / free-text subject search ("tickets about/regarding/related to/mentioning <topic>")
  const topicMatch = raw.match(
    /\btickets?\s+(?:about|regarding|related\s+to|mentioning|concerning)\s+([A-Za-z0-9][A-Za-z0-9\s/_-]{1,40}?)(?=\s+(?:in|from|excluding|except|without|today|yesterday|this\s+(?:week|month))\b|[?.!,]|$)/i,
  );
  if (topicMatch && topicMatch[1]) {
    patch.search_topic = topicMatch[1].trim();
  }

  // Recency / sort order understanding ("recently added/created tickets", "tickets added recently", "latest/newest/oldest tickets")
  if (
    /\b(?:recent(?:ly)?\s+(?:added|created|raised|submitted|opened)?\s*tickets?|tickets?\s+(?:(?:that|which)\s+(?:were|are)\s+)?(?:added|created|raised|submitted|opened)\s+recent(?:ly)?|(?:latest|newest)\s+tickets?)\b/i.test(
      low,
    )
  ) {
    patch.sort_order = "newest";
  } else if (/\boldest\s+tickets?\b/i.test(low)) {
    patch.sort_order = "oldest";
  }

  // Assignee extraction ("assigned to <Name>" or "unassigned")
  if (/\bany\s+assignee\b|\ball\s+assignees\b/.test(low)) {
    patch.assignee = null;
  } else if (/\bunassigned\b/.test(low)) {
    patch.assignee = "__UNASSIGNED__";
  } else {
    const asgMatch = raw.match(
      /\b(?:assigned\s+to|handled\s+by)\s+([A-Za-z][A-Za-z.\s]{1,40}?)(?=\s+(?:in|with|on|for|created|raised|submitted|and|or|today|yesterday|this\s+(?:week|month)|(?:last|past)\s+\d+\s+days?)\b|[?.!,]|$)/i,
    );
    if (asgMatch && asgMatch[1]) {
      const candidate = asgMatch[1].trim();
      if (!/^(?:me|anyone|someone)$/i.test(candidate)) {
        patch.assignee = candidate;
      }
    }
  }

  return patch;
};

const isShowRemainingReply = (text = "") =>
  /^(?:show|list|view|get)\s+(?:the\s+)?(?:remaining|next|more)\s+tickets?\b/i.test(
    String(text || "").trim(),
  );

export const resolveCombinedFilters = (
  conversationHistory = [],
  currentMessage = "",
  availableCategories = [],
  availableDepartments = [],
  availableSubCategories = [],
  availableItems = [],
) => {
  let state = {
    priorities: null,
    statuses: null,
    category: null,
    sub_category: null,
    department: null,
    dateRange: null,
    requester: null,
    assignee: null,
  };

  const userTurns = [
    ...(Array.isArray(conversationHistory) ? conversationHistory : [])
      .filter(
        (m) =>
          m?.role === "user" &&
          m?.content &&
          !isScopeSelectionReply(m.content) &&
          !isShowRemainingReply(m.content),
      )
      .map((m) => m.content),
    ...(isScopeSelectionReply(currentMessage) || isShowRemainingReply(currentMessage)
      ? []
      : [currentMessage]),
  ];

  for (const turn of userTurns) {
    const patch = extractFiltersFromText(
      turn,
      availableCategories,
      availableDepartments,
      availableSubCategories,
      availableItems,
    );
    if (patch.resetUnspecified) {
      state = {
        priorities: "priorities" in patch ? patch.priorities : null,
        statuses: "statuses" in patch ? patch.statuses : null,
        category: "category" in patch ? patch.category : null,
        sub_category: "sub_category" in patch ? patch.sub_category : null,
        item: "item" in patch ? patch.item : null,
        department: "department" in patch ? patch.department : null,
        dateRange: "dateRange" in patch ? patch.dateRange : null,
        requester: "requester" in patch ? patch.requester : null,
        assignee: "assignee" in patch ? patch.assignee : null,
        exclude_priorities: "exclude_priorities" in patch ? patch.exclude_priorities : null,
        exclude_statuses: "exclude_statuses" in patch ? patch.exclude_statuses : null,
        exclude_categories: "exclude_categories" in patch ? patch.exclude_categories : null,
        exclude_sub_categories: "exclude_sub_categories" in patch ? patch.exclude_sub_categories : null,
        exclude_items: "exclude_items" in patch ? patch.exclude_items : null,
        exclude_departments: "exclude_departments" in patch ? patch.exclude_departments : null,
        exclude_ticket_ids: "exclude_ticket_ids" in patch ? patch.exclude_ticket_ids : null,
        search_topic: "search_topic" in patch ? patch.search_topic : null,
        sort_order: "sort_order" in patch ? patch.sort_order : null,
        ambiguous_cat_dept: patch.ambiguous_cat_dept || null,
      };
      continue;
    }
    if ("priorities" in patch) state.priorities = patch.priorities;
    if ("statuses" in patch) state.statuses = patch.statuses;
    if ("category" in patch) state.category = patch.category;
    if ("sub_category" in patch) state.sub_category = patch.sub_category;
    if ("item" in patch) state.item = patch.item;
    if ("department" in patch) state.department = patch.department;
    if ("dateRange" in patch) state.dateRange = patch.dateRange;
    if ("requester" in patch) state.requester = patch.requester;
    if ("assignee" in patch) state.assignee = patch.assignee;
    if ("exclude_priorities" in patch) state.exclude_priorities = patch.exclude_priorities;
    if ("exclude_statuses" in patch) state.exclude_statuses = patch.exclude_statuses;
    if ("exclude_categories" in patch) state.exclude_categories = patch.exclude_categories;
    if ("exclude_sub_categories" in patch) state.exclude_sub_categories = patch.exclude_sub_categories;
    if ("exclude_items" in patch) state.exclude_items = patch.exclude_items;
    if ("exclude_departments" in patch) state.exclude_departments = patch.exclude_departments;
    if ("exclude_ticket_ids" in patch) state.exclude_ticket_ids = patch.exclude_ticket_ids;
    if ("search_topic" in patch) state.search_topic = patch.search_topic;
    if ("sort_order" in patch) state.sort_order = patch.sort_order;
    state.ambiguous_cat_dept = patch.ambiguous_cat_dept || null;
  }

  return state;
};

export const getTicketResolvedAt = (ticket) => {
  if (!ticket || typeof ticket !== "object") return null;
  if (Array.isArray(ticket.history)) {
    for (let i = ticket.history.length - 1; i >= 0; i -= 1) {
      const ev = ticket.history[i];
      if (!ev || typeof ev !== "object") continue;
      const action = String(ev.action || "").toLowerCase();
      const to = String(ev.to || "").toLowerCase();
      if (action === "resolve" || to === "resolved") {
        const rawDt = ev.iso_at || ev.at;
        if (rawDt) {
          const parsed = new Date(rawDt);
          if (!Number.isNaN(parsed.getTime())) return parsed.toISOString();
        }
      }
    }
  }
  if (String(ticket.status || "").toLowerCase() === "resolved" && ticket.updated_at) {
    const parsed = new Date(ticket.updated_at);
    if (!Number.isNaN(parsed.getTime())) return parsed.toISOString();
  }
  return null;
};

export const applyCombinedFilters = (tickets, filters) => {
  const isResolvedDateFilter =
    Array.isArray(filters.statuses) &&
    filters.statuses.length === 1 &&
    filters.statuses[0] === "Resolved";

  return tickets.filter((t) => {
    if (Array.isArray(filters.priorities) && filters.priorities.length > 0) {
      if (!filters.priorities.includes(t.priority || "Medium")) return false;
    }
    if (Array.isArray(filters.exclude_priorities) && filters.exclude_priorities.length > 0) {
      if (filters.exclude_priorities.includes(t.priority || "Medium")) return false;
    }
    if (Array.isArray(filters.statuses) && filters.statuses.length > 0) {
      if (!filters.statuses.includes(t.status || "Open")) return false;
    }
    if (Array.isArray(filters.exclude_statuses) && filters.exclude_statuses.length > 0) {
      if (filters.exclude_statuses.includes(t.status || "Open")) return false;
    }
    if (filters.category) {
      if (String(t.category || "Others").toLowerCase() !== filters.category.toLowerCase()) {
        return false;
      }
    }
    if (Array.isArray(filters.exclude_categories) && filters.exclude_categories.length > 0) {
      const tCat = String(t.category || "Others").toLowerCase();
      if (filters.exclude_categories.some((c) => c.toLowerCase() === tCat)) return false;
    }
    if (filters.sub_category) {
      if (String(t.sub_category || "").toLowerCase() !== filters.sub_category.toLowerCase()) {
        return false;
      }
    }
    if (Array.isArray(filters.exclude_sub_categories) && filters.exclude_sub_categories.length > 0) {
      const tSub = String(t.sub_category || "").toLowerCase();
      if (filters.exclude_sub_categories.some((s) => s.toLowerCase() === tSub)) return false;
    }
    if (filters.item) {
      if (String(t.item || "").toLowerCase() !== filters.item.toLowerCase()) {
        return false;
      }
    }
    if (Array.isArray(filters.exclude_items) && filters.exclude_items.length > 0) {
      const tItem = String(t.item || "").toLowerCase();
      if (filters.exclude_items.some((it) => it.toLowerCase() === tItem)) return false;
    }
    if (filters.department) {
      const dept = String(t.creator_dept || t.byDept || "").toLowerCase();
      const target = filters.department.toLowerCase();
      if (!dept || (!dept.includes(target) && !target.includes(dept))) {
        return false;
      }
    }
    if (Array.isArray(filters.exclude_departments) && filters.exclude_departments.length > 0) {
      const dept = String(t.creator_dept || t.byDept || "").toLowerCase();
      if (dept && filters.exclude_departments.some((d) => dept.includes(d.toLowerCase()) || d.toLowerCase().includes(dept))) {
        return false;
      }
    }
    if (Array.isArray(filters.exclude_ticket_ids) && filters.exclude_ticket_ids.length > 0) {
      if (filters.exclude_ticket_ids.includes(String(t.id || "").toUpperCase())) return false;
    }
    if (filters.dateRange && (filters.dateRange.from || filters.dateRange.to)) {
      const dateStr = isResolvedDateFilter ? getTicketResolvedAt(t) : t.created_at;
      if (!dateStr) return false;
      const ts = new Date(dateStr).getTime();
      if (Number.isNaN(ts)) return false;
      if (filters.dateRange.from && ts < new Date(filters.dateRange.from).getTime()) {
        return false;
      }
      if (filters.dateRange.to && ts > new Date(filters.dateRange.to).getTime()) {
        return false;
      }
    }
    if (filters.requester) {
      const reqName = String(t.created_by_name || t.byName || t.requester || "").toLowerCase();
      const target = filters.requester.toLowerCase();
      if (!reqName || !reqName.includes(target)) {
        return false;
      }
    }
    if (filters.assignee) {
      if (filters.assignee === "__UNASSIGNED__") {
        if (t.assignee_name || t.assignee_id) return false;
      } else {
        const asgName = String(t.assignee_name || "").toLowerCase();
        const target = filters.assignee.toLowerCase();
        if (!asgName || !asgName.includes(target)) {
          return false;
        }
      }
    }
    if (filters.search_topic) {
      const hay = normalizeCatalogPhrase(
        `${t.title || ""} ${t.description || ""} ${t.category || ""} ${t.sub_category || ""} ${t.item || ""}`,
      );
      const topicTokens = normalizeCatalogPhrase(filters.search_topic)
        .split(/[^a-z0-9]+/)
        .filter((w) => w.length >= 2);
      if (topicTokens.length > 0 && !topicTokens.every((tok) => hay.includes(tok))) {
        return false;
      }
    }
    return true;
  });
};

const TICKET_ID_RE = /\b(TKT-\d+)\b/i;
const NUMERIC_TICKET_RE =
  /(?:\bticket\s*(?:#|no\.?|number|id)?\s*[:=-]?\s*(\d{1,8})\b|\b(\d{3,8})\s+ticket\b)/i;

const extractExplicitTicketIds = (text = "") => {
  const s = String(text || "");
  const ids = [];
  const seen = new Set();
  const globalRe = /\b(TKT-\d+)\b/gi;
  let m;
  while ((m = globalRe.exec(s)) !== null) {
    const id = m[1].toUpperCase();
    if (!seen.has(id)) {
      seen.add(id);
      ids.push(id);
    }
  }
  if (ids.length === 0) {
    const numMatch = s.match(NUMERIC_TICKET_RE);
    if (numMatch) {
      const num = numMatch[1] || numMatch[2];
      if (num) ids.push(`TKT-${num}`);
    }
  }
  return ids;
};

export const resolveTargetTicketIds = (message = "", conversationHistory = []) => {
  const directIds = extractExplicitTicketIds(message);
  if (directIds.length > 0) {
    return directIds;
  }

  const low = String(message || "").toLowerCase();
  const isDashboardOrFilterQuery =
    /\b(all\s+(?:the\s+|my\s+)?tickets|my\s+tickets|dashboard|overview|statistics|stats|breakdown|by\s+(?:priority|status|category|categories|department|departments|dept|depts)|active\s+tickets|tickets)\b/i.test(
      low,
    );
  if (isDashboardOrFilterQuery) {
    return [];
  }

  const isFollowUpOnTicket =
    /\b(it|its|that\s+ticket|this\s+ticket|same\s+ticket|these\s+tickets?|those\s+tickets?)\b/i.test(low) ||
    /^(?:what\s+is\s+|how\s+long\s+)?(?:the\s+)?(?:priority|current\s+status|status|pending\s+action|assignee|assigned|history|clarification|details|summary|stage\s+wait|stage\s+duration|wait\s+time)\s*\??$/i.test(
      low.trim(),
    );
  if (!isFollowUpOnTicket || !Array.isArray(conversationHistory)) {
    return [];
  }

  for (let i = conversationHistory.length - 1; i >= 0; i -= 1) {
    const turn = conversationHistory[i];
    if (!turn || typeof turn.content !== "string") continue;
    const histIds = extractExplicitTicketIds(turn.content);
    if (histIds.length > 0) {
      return histIds;
    }
  }
  return [];
};

export const resolveTargetTicketId = (message = "", conversationHistory = []) => {
  const ids = resolveTargetTicketIds(message, conversationHistory);
  return ids.length > 0 ? ids[0] : null;
};

const formatDateDDMMYYYY = (rawDate) => {
  if (!rawDate) return null;
  const d = new Date(rawDate);
  if (Number.isNaN(d.getTime())) return null;
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const yyyy = d.getFullYear();
  return `${dd}-${mm}-${yyyy}`;
};

const computeDailyTrend7d = (tickets = []) => {
  const now = new Date();
  const cutoff = new Date(now);
  cutoff.setHours(0, 0, 0, 0);
  cutoff.setDate(cutoff.getDate() - 6);

  const grouped = new Map();
  let total7d = 0;

  const sorted = [...tickets].sort(
    (a, b) => new Date(a.created_at || 0).getTime() - new Date(b.created_at || 0).getTime(),
  );

  for (const t of sorted) {
    if (!t.created_at) continue;
    const created = new Date(t.created_at);
    if (Number.isNaN(created.getTime()) || created < cutoff || created > now) continue;
    const dateKey = formatDateDDMMYYYY(created);
    if (!dateKey) continue;
    if (!grouped.has(dateKey)) grouped.set(dateKey, []);
    grouped.get(dateKey).push({
      id: String(t.id),
      title: String(t.title || "").slice(0, 100),
      status: String(t.status || "Open"),
    });
    total7d += 1;
  }

  return {
    total_7d: total7d,
    daily_groups: Array.from(grouped.entries()).map(([date, dayTickets]) => ({
      date,
      tickets: dayTickets,
    })),
  };
};

const buildScopeChoicesIfAmbiguous = (role, message = "") => {
  if (!["Admin", "Approver", "Support Team"].includes(role)) return [];
  const msg = String(message || "").trim();
  if (!msg) return [];
  if (/\b(?:my|mine|i\s+created|raised\s+by\s+me)\b/i.test(msg)) return [];
  if (/\b(?:all|organization|company|team|everyone)\b/i.test(msg)) return [];
  if (!/\b(?:tickets?|requests?|issues?|priority|critical|high|medium|low|open|pending|active|resolved|rejected|clarification)\b/i.test(msg)) {
    return [];
  }
  const cleaned = msg
    .replace(/^(?:show|list|find|get|display|give\s+me|what\s+are)\s+(?:the\s+)?/i, "")
    .replace(/[?.!]+$/, "")
    .trim();
  if (!cleaned || cleaned.length > 60) return [];
  return [`My ${cleaned}`, `All ${cleaned}`];
};

const buildRichTicketRecord = (ticket) => {
  const stageRef = ticket.stage_entered_at || ticket.updated_at || ticket.created_at || null;
  const stageElapsedHours = stageRef
    ? Math.max(0, (Date.now() - new Date(stageRef).getTime()) / 3600000)
    : null;
  const totalAgeHours = ticket.created_at
    ? Math.max(0, (Date.now() - new Date(ticket.created_at).getTime()) / 3600000)
    : null;

  return {
    ...compactTicket(ticket),
    sub_category: ticket.sub_category || null,
    item: ticket.item || null,
    description: String(ticket.description || "").slice(0, 1500),
    requester: ticket.created_by_name || null,
    created_by_name: ticket.created_by_name || null,
    approver_name: ticket.approver_name || null,
    assignee_name: ticket.assignee_name || null,
    created_at: ticket.created_at || null,
    updated_at: ticket.updated_at || null,
    stage_wait_duration: stageElapsedHours !== null ? formatDurationFromHours(stageElapsedHours) : null,
    total_age_duration: totalAgeHours !== null ? formatDurationFromHours(totalAgeHours) : null,
    clarification: ticket.clarification ? String(ticket.clarification).slice(0, 500) : null,
    approver_reason: ticket.approver_reason ? String(ticket.approver_reason).slice(0, 500) : null,
    resolution: ticket.resolution ? String(ticket.resolution).slice(0, 500) : null,
    clarifications: Array.isArray(ticket.clarifications) ? ticket.clarifications.slice(-5) : [],
    history: Array.isArray(ticket.history) ? ticket.history.slice(-10) : [],
  };
};

const fetchAuthorizedSingleTicketContext = async (authorizedList, targetTicketId) => {
  const isAuthorized = authorizedList.some(
    (t) => String(t.id).toUpperCase() === String(targetTicketId).toUpperCase(),
  );
  if (!isAuthorized) {
    return {
      scope: "ticket_detail",
      ticket_lookup_error: true,
      ticket: null,
    };
  }

  const ticket = await ticketService.getTicketById(targetTicketId);
  if (!ticket) {
    return {
      scope: "ticket_detail",
      ticket_lookup_error: true,
      ticket: null,
    };
  }

  return {
    scope: "ticket_detail",
    ticket: buildRichTicketRecord(ticket),
  };
};

const fetchAuthorizedMultipleTicketsContext = async (authorizedList, targetTicketIds = []) => {
  const uniqueIds = [...new Set(targetTicketIds.map((id) => String(id).toUpperCase()))].slice(0, 8);
  if (uniqueIds.length === 1) {
    return await fetchAuthorizedSingleTicketContext(authorizedList, uniqueIds[0]);
  }

  const authorizedMap = new Map(
    authorizedList.map((t) => [String(t.id).toUpperCase(), t]),
  );

  const tickets = [];
  const missingIds = [];

  for (const tid of uniqueIds) {
    if (!authorizedMap.has(tid)) {
      missingIds.push(tid);
      continue;
    }
    const fullTicket = await ticketService.getTicketById(tid);
    if (!fullTicket) {
      missingIds.push(tid);
      continue;
    }
    tickets.push(buildRichTicketRecord(fullTicket));
  }

  if (tickets.length === 0) {
    return {
      scope: "ticket_detail",
      ticket_lookup_error: true,
      ticket: null,
      missing_ticket_ids: missingIds,
    };
  }

  return {
    scope: "ticket_detail",
    tickets_detail: tickets,
    missing_ticket_ids: missingIds,
  };
};

const fetchPublicCategoryCatalog = async (formState = null) => {
  const [catRes, subRes, itemRes] = await Promise.all([
    pool.query(
      `SELECT category_id, name FROM categories WHERE active = true ORDER BY sort_order ASC, name ASC`,
    ),
    pool.query(
      `SELECT sub_category_id, category_id, name FROM sub_categories WHERE active = true ORDER BY sort_order ASC, name ASC`,
    ),
    pool.query(
      `SELECT item_id, sub_category_id, name FROM items WHERE active = true ORDER BY sort_order ASC, name ASC`,
    ),
  ]);

  return {
    scope: "category_catalog",
    categories: catRes.rows,
    sub_categories: subRes.rows,
    items: itemRes.rows,
    ...(formState && typeof formState === "object" ? { current_form: formState } : {}),
  };
};

const fetchNewTicketCatalog = async (formState = null) => {
  const catalog = await fetchPublicCategoryCatalog(formState);
  return {
    ...catalog,
    scope: "new_ticket",
  };
};

const fetchMasterDataCatalog = async () => {
  const [catRes, subRes, itemRes, deptRes] = await Promise.all([
    pool.query(
      `SELECT c.category_id, c.name,
              COALESCE(json_agg(m.department ORDER BY m.department) FILTER (WHERE m.department IS NOT NULL), '[]') AS departments
       FROM categories c
       LEFT JOIN category_department_mapping m ON c.category_id = m.category_id
       GROUP BY c.category_id
       ORDER BY c.sort_order ASC, c.name ASC`,
    ),
    pool.query(
      `SELECT sub_category_id, category_id, name FROM sub_categories ORDER BY sort_order ASC, name ASC`,
    ),
    pool.query(
      `SELECT item_id, sub_category_id, name FROM items ORDER BY sort_order ASC, name ASC`,
    ),
    pool.query(
      `SELECT department_id, name FROM departments WHERE active = true ORDER BY name ASC`,
    ),
  ]);

  return {
    scope: "master_data",
    categories: catRes.rows,
    sub_categories: subRes.rows,
    items: itemRes.rows,
    departments: deptRes.rows,
  };
};

const fetchEmployeesSummary = async () => {
  const [empRes, deptRes] = await Promise.all([
    pool.query(
      `SELECT e.employee_id, e.name, e.email, e.role, e.department, e.active, e.created_at,
              m.name AS manager_name,
              (SELECT COUNT(*)::int FROM tickets t WHERE t.created_by = e.employee_id) AS ticket_count
       FROM employees e
       LEFT JOIN employees m ON m.employee_id = e.manager_id
       ORDER BY e.name ASC`,
    ),
    pool.query(
      `SELECT name FROM departments WHERE active = true ORDER BY name ASC`,
    ),
  ]);
  const rows = empRes.rows;
  const activeRows = rows.filter((r) => r.active !== false);
  const byRole = {};
  const byDepartment = {};
  for (const r of activeRows) {
    const rl = r.role || "Employee";
    byRole[rl] = (byRole[rl] || 0) + 1;
    if (r.department) {
      byDepartment[r.department] = (byDepartment[r.department] || 0) + 1;
    }
  }
  return {
    scope: "employees",
    departments: deptRes.rows.map((d) => d.name),
    employees_summary: {
      total_employees: rows.length,
      active_employees: activeRows.length,
      inactive_employees: rows.length - activeRows.length,
      by_role: byRole,
      by_department: byDepartment,
    },
    employees: rows.slice(0, 200).map((r) => ({
      employee_id: r.employee_id,
      name: r.name,
      email: r.email,
      role: r.role,
      department: r.department,
      active: r.active !== false,
      created_at: r.created_at || null,
      manager_name: r.manager_name || null,
      ticket_count: r.ticket_count || 0,
    })),
  };
};

const isShowRemainingNotificationsReply = (text = "") =>
  /^(?:show|list|view|get)\s+(?:the\s+)?(?:remaining|next|more)\s+notifications?\b/i.test(
    String(text || "").trim(),
  );

const fetchUserNotificationsSummary = async (employeeId, message = "", conversationHistory = []) => {
  const isRemaining = isShowRemainingNotificationsReply(message);
  let effectiveMsg = String(message || "");
  let offset = 0;

  if (isRemaining && Array.isArray(conversationHistory)) {
    let steps = 1;
    for (let i = conversationHistory.length - 1; i >= 0; i -= 1) {
      const turn = conversationHistory[i];
      if (turn?.role !== "user" || !turn.content) continue;
      if (isShowRemainingNotificationsReply(turn.content)) {
        steps += 1;
        continue;
      }
      effectiveMsg = turn.content;
      break;
    }
    offset = steps * 10;
  }

  const low = effectiveMsg.toLowerCase();
  let filterMode = "all";
  let whereExtra = "";
  if (/\b(?:unread|not\s+read|haven'?t\s+read|have\s+not\s+read)\b/.test(low)) {
    filterMode = "unread";
    whereExtra = "AND is_read = false";
  } else if (/\b(?:already\s+read|read\s+notifications?)\b/.test(low)) {
    filterMode = "read";
    whereExtra = "AND is_read = true";
  } else if (/\b(?:last|latest|newest|most\s+recent)\b/.test(low)) {
    filterMode = "latest";
  }

  const [countRes, unreadRes, rowsRes] = await Promise.all([
    pool.query(
      `SELECT COUNT(*)::int AS total FROM notifications WHERE employee_id = $1 ${whereExtra}`,
      [employeeId],
    ),
    pool.query(
      `SELECT COUNT(*)::int AS unread FROM notifications WHERE employee_id = $1 AND is_read = false`,
      [employeeId],
    ),
    pool.query(
      `SELECT ticket_id, title, message, is_read, created_at
       FROM notifications
       WHERE employee_id = $1 ${whereExtra}
       ORDER BY created_at DESC, notification_id DESC
       LIMIT $2 OFFSET $3`,
      [employeeId, filterMode === "latest" ? 1 : 10, filterMode === "latest" ? 0 : offset],
    ),
  ]);

  const totalMatching = Number(countRes.rows[0]?.total || 0);
  const unreadCount = Number(unreadRes.rows[0]?.unread || 0);
  const rows = rowsRes.rows;
  const remainingCount = filterMode === "latest" ? 0 : Math.max(0, totalMatching - (offset + rows.length));

  return {
    scope: "notifications",
    notifications_summary: {
      filter_mode: filterMode,
      total_matching: totalMatching,
      page_offset: offset,
      remaining_count: remainingCount,
      is_remaining_batch: isRemaining,
      unread_count: unreadCount,
      notifications: rows.map((r) => ({
        ticket_id: r.ticket_id || null,
        title: r.title || null,
        message: String(r.message || "").slice(0, 300),
        is_read: Boolean(r.is_read),
        created_at: r.created_at || null,
      })),
    },
  };
};

const isScopeSelectionReply = (text = "") => {
  const t = String(text || "").trim();
  if (/^(?:1\.?\s*)?my\s+tickets?$/i.test(t)) return "my";
  if (/^(?:2\.?\s*)?all\s+tickets?$/i.test(t)) return "all";
  return null;
};

const hasApprovalHistory = (ticket) => {
  if (extractApprovedByActor(ticket)) return true;
  if (!Array.isArray(ticket?.history)) return false;
  return ticket.history.some((entry) => {
    if (!entry || typeof entry !== "object") return false;
    const action = String(entry.action || "").toLowerCase();
    const from = String(entry.from || "").toLowerCase();
    const to = String(entry.to || "").toLowerCase();
    const note = String(entry.note || "").toLowerCase();
    return (
      action === "approve" ||
      (from === "pending approval" && to === "open" && note.startsWith("approved"))
    );
  });
};

const hasRejectionHistory = (ticket) => {
  if (String(ticket?.status || "").toLowerCase() === "rejected") return true;
  if (!Array.isArray(ticket?.history)) return false;
  return ticket.history.some((entry) => {
    if (!entry || typeof entry !== "object") return false;
    const action = String(entry.action || "").toLowerCase();
    const to = String(entry.to || "").toLowerCase();
    return action === "reject" || to === "rejected";
  });
};

const buildApprovalSummary = (list = []) => {
  const pending = list.filter((t) => t.status === "Pending Approval");
  const approvedTickets = list.filter((t) => hasApprovalHistory(t));
  const rejectedTickets = list.filter((t) => hasRejectionHistory(t));

  const decidedCount = approvedTickets.length + rejectedTickets.length;
  const approvalRatePct =
    decidedCount > 0 ? Math.round((approvedTickets.length / decidedCount) * 1000) / 10 : null;

  const rejectionReasons = {};
  for (const t of rejectedTickets) {
    const reason = String(t.approver_reason || "").trim();
    if (!reason) continue;
    rejectionReasons[reason] = (rejectionReasons[reason] || 0) + 1;
  }

  const pendingSorted = [...pending].sort((a, b) => {
    const ta = new Date(a.stage_entered_at || a.updated_at || a.created_at || 0).getTime();
    const tb = new Date(b.stage_entered_at || b.updated_at || b.created_at || 0).getTime();
    return ta - tb;
  });
  const topPending = pendingSorted[0] || null;

  return {
    total_tickets: list.length,
    pending_approval_count: pending.length,
    approved_count: approvedTickets.length,
    rejected_count: rejectedTickets.length,
    approval_rate_pct: approvalRatePct,
    by_actual_approver: computeNamedFieldCounts(approvedTickets, (t) => extractApprovedByActor(t)),
    by_rejector: computeNamedFieldCounts(rejectedTickets, (t) =>
      extractHistoryActor(t, ["reject"], ["rejected"]),
    ),
    pending_by_department: computeDepartmentCounts(pending),
    pending_by_category: computeCategoryCounts(pending),
    rejection_reasons: rejectionReasons,
    longest_pending_approval: topPending
      ? {
          id: String(topPending.id),
          title: String(topPending.title || "").slice(0, 120),
          status: String(topPending.status || "Pending Approval"),
          stage_wait_duration: formatDurationFromHours(
            Math.max(
              0,
              (Date.now() -
                new Date(
                  topPending.stage_entered_at || topPending.updated_at || topPending.created_at || Date.now(),
                ).getTime()) /
                3600000,
            ),
          ),
        }
      : null,
  };
};

const detectExplicitScopeInText = (text = "") => {
  const s = String(text || "");
  const sel = isScopeSelectionReply(s);
  if (sel) return sel;
  const hasMy = /\b(?:my|mine|i\s+created|raised\s+by\s+me|assigned\s+to\s+me)\b/i.test(s);
  const hasAll =
    /\b(?:all\s+(?:[\w\s-]{0,30}\s+)?tickets?|organization|company|everyone|which\s+department|who\s+(?:resolved|created|approved|rejected)|which\s+(?:employees?|creators?|requesters?)\s+(?:have\s+)?(?:created|raised|submitted)|tickets?\s+per\s+employee|approval\s+(?:trends?|patterns?|stats|statistics|summary|overview|metrics|rate|breakdown)|approved\s+(?:vs|and)\s+rejected)\b/i.test(
      s,
    );
  if (hasMy && !hasAll) return "my";
  if (hasAll) return "all";
  return null;
};

const getRoleMyTickets = (role, employeeId, list) => {
  if (role === "Employee") return list;
  if (role === "Support Team") {
    return list.filter(
      (t) =>
        Number(t.created_by) === Number(employeeId) ||
        Number(t.assignee_id) === Number(employeeId),
    );
  }
  if (role === "Approver") {
    return list.filter(
      (t) =>
        Number(t.created_by) === Number(employeeId) ||
        Number(t.approver_id) === Number(employeeId),
    );
  }
  return list.filter((t) => Number(t.created_by) === Number(employeeId));
};

export const buildAuthorizedContext = async ({
  user,
  page,
  ticketId = null,
  formState = null,
  insightContext = null,
  message = "",
  conversationHistory = [],
}) => {
  const { employeeId, role } = user;
  const msg = normalizeTypoKeywords(String(message || ""));

  // Strict page-level access checks
  if (page === "all_dashboard" && !["Approver", "Support Team", "Admin"].includes(role)) {
    throw new ContextAccessError(403, "You do not have permission to access All Tickets Dashboard AI.");
  }
  if (page === "master_data" && role !== "Admin") {
    throw new ContextAccessError(403, "Only Admin can access Master Data AI.");
  }
  if (page === "employees" && role !== "Admin") {
    throw new ContextAccessError(403, "Only Admin can access Employees AI.");
  }

  // Detect cross-module intents from message regardless of the page where chat was opened
  const targetTicketIds = resolveTargetTicketIds(msg, conversationHistory);
  const asksNotifications =
    /\b(notifications?|unread\s+alerts?|my\s+alerts?)\b/i.test(msg) ||
    isShowRemainingNotificationsReply(msg);
  const isZeroTicketEmployeesQuery =
    /\b(?:not\s+created\s+any\s+tickets?|zero\s+tickets?|0\s+tickets?|without\s+(?:any\s+)?tickets?|haven'?t\s+created\s+(?:any\s+)?tickets?)\b/i.test(
      msg,
    );
  const isTicketCreatorAggregationQuery =
    !isZeroTicketEmployeesQuery &&
    /\b(?:most\s+tickets?|least\s+tickets?|fewest\s+tickets?|highest\s+tickets?|tickets?\s+(?:created|raised|submitted)|(?:created|raised|submitted)\s+(?:the\s+)?(?:most|least|fewest)\s+tickets?|tickets?\s+per\s+employee|tickets?\s+by\s+employee|employee\s+ticket\s+counts?)\b/i.test(
      msg,
    );
  const asksEmployees =
    !isTicketCreatorAggregationQuery &&
    (/\b(employees?|staff|directory|headcount|who\s+reports\s+to|reporting\s+to|direct\s+reports|(?:employees?|people|staff|members?|team)\s+(?:under|reporting\s+to)|manager\s+(?:for|of)|'s\s+manager|who\s+is\s+.+?\s+manager|approver\s+(?:for|of)|'s\s+approver|who\s+(?:is|will\s+be)\s+(?:the\s+)?approver|support\s+team\s+(?:members?|list|employees?)|list\s+(?:all\s+)?support\s+team|show\s+(?:all\s+)?support\s+team|recent(?:ly)?\s+(?:added|created|joined|hired|onboarded)?\s*(?:employees?|staff|users?)|(?:employees?|staff|users?|who)\s+(?:(?:were|was|are|who)\s+)?(?:added|created|joined|hired|onboarded)\s+recent(?:ly)?|newly\s+(?:added|created|joined|hired|onboarded)|(?:latest|newest)\s+(?:employees?|staff|users?)|joining\s+dates?|when\s+did\s+.+?\s+join\b|(?:show|list|display|get|give)(?:\s+me)?\s+(?:the\s+|all\s+)?(?:approvers?|admins?|administrators?|managers?)|who\s+are\s+(?:the\s+)?(?:approvers?|admins?|administrators?|managers?)|employee\s+id|role\s+of\b|full\s+details\s+of\b|what\s+departments?\s+are\s+present|departments?\s+has\s+the\s+(?:most|least)\s+employees?|add\s+an?\s+employee|not\s+created\s+any\s+tickets?|zero\s+tickets?|without\s+tickets?|who\s+would\s+be\s+the\s+manager)\b/i.test(
      msg,
    )) &&
    !/\b(tkt-\d+|approved\s+by|pending\s+approval|high[\s-]priority|critical[\s-]priority)\b/i.test(msg);

  const isInsightExplainPrompt =
    /^Explain(?:\s+the)?\s+.+\s+insight(?:\s+in\s+detail)?\.?$/i.test(msg.trim());

  const asksDraftRetrieval =
    !isInsightExplainPrompt &&
    /\b(?:where\s+is\s+(?:my\s+|the\s+)?(?:ticket\s+)?draft|(?:show|view|open|resume|get|display|return\s+to|back\s+to|continue|find)\s+(?:my\s+|the\s+)?(?:current\s+|active\s+|ticket\s+)?draft|my\s+(?:current\s+|active\s+)?(?:ticket\s+)?draft)\b/i.test(
      msg,
    );

  const asksActiveDraftFieldEdit =
    !isInsightExplainPrompt &&
    Boolean(formState && (formState.title || formState.desc || formState.cat)) &&
    /\b(?:change|set|update|switch|edit|modify)\s+(?:the\s+)?(?:ticket\s+|draft\s+)?(?:title|description|priority|categor(?:y|ies)|sub[\s-]*categor(?:y|ies)|item)\b/i.test(
      msg,
    );

  const lastAssistantMsg = Array.isArray(conversationHistory)
    ? [...conversationHistory].reverse().find((m) => m?.role === "assistant" && m?.content)?.content || ""
    : "";
  const isPendingClassificationSwitchReply =
    /Are you sure you want to switch to/i.test(lastAssistantMsg) &&
    !/\b(my\s+tickets?|all\s+tickets?|tkt-\d+|dashboard|breakdown|notifications?|employees?)\b/i.test(msg);

  const asksNewTicketExplicit =
    !isInsightExplainPrompt &&
    (asksDraftRetrieval ||
      asksActiveDraftFieldEdit ||
      isPendingClassificationSwitchReply ||
      /\b(new\s+ticket|draft\s+(?:a\s+)?ticket|create\s+(?:a\s+)?ticket|raise\s+(?:a\s+)?ticket|submit\s+(?:a\s+)?ticket|how\s+can\s+i\s+(?:create|raise|submit)\s+(?:a\s+)?ticket|i\s+need\s+to\s+report\b|help\s+me\s+(?:submit|create|raise|categorize|draft)\s+(?:a\s+)?ticket)\b/i.test(
        msg,
      ));

  const isClearlyNonNewTicketQuery =
    isInsightExplainPrompt ||
    (!asksNewTicketExplicit &&
      (/\b(how\s+many|total\s+(?:number\s+of\s+)?tickets?|ticket\s+count|breakdown|by\s+(?:priority|status|category|department)|compare\s+(?:departments?|categories|priorities|statuses)|which\s+(?:ticket|department|category|priority|status)|summarize|summary|overview|my\s+tickets|all\s+tickets|resolved\s+this\s+week|waiting\s+longest|longest\s+waiting|approved\s+by|pending\s+approval|clarification\s+needed|excluding|tickets)\b/i.test(
        msg,
      ) ||
        /^(?:show|list|display|find|get|view|search|fetch|give\s+me|who\s+(?:is|has|approved)|what\s+(?:is\s+the\s+total|are\s+(?:the\s+)?(?:categories|departments|priorities|statuses)))\b/i.test(
          msg.trim(),
        )));

  const inNewTicketConversation =
    !isInsightExplainPrompt &&
    Array.isArray(conversationHistory) &&
    conversationHistory.length > 0 &&
    conversationHistory.some(
      (m) =>
        m?.content &&
        /\b(how\s+can\s+i\s+(?:create|raise|submit)\s+(?:a\s+)?ticket|create\s+(?:a\s+)?ticket|draft\s+(?:a\s+)?ticket|i\s+need\s+to\s+report|ticket\s+draft|which\s+category|what\s+is\s+the\s+issue|describe\s+your\s+issue)\b/i.test(
          m.content,
        ),
    ) &&
    targetTicketIds.length === 0 &&
    !asksNotifications &&
    !asksEmployees &&
    !isClearlyNonNewTicketQuery;

  const asksNewTicket = !isInsightExplainPrompt && (asksNewTicketExplicit || inNewTicketConversation);

  const asksAdminMasterDataMgmt =
    /\b(master\s*data|under\s+which\s+(?:category|subcategory|sub-category)\s+can\s+i\s+(?:create|add)|which\s+category\s+should\s+i\s+create|what\s+subcategory\s+would\s+be\s+suitable|where\s+should\s+i\s+add\s+this\s+item|create\s+(?:this|a)\s+(?:category|subcategory|sub-category|item)|existing\s+category\s+or\s+subcategory|suggest(?:ions)?\s+(?:for\s+)?(?:new\s+)?(?:categor(?:y|ies)|sub[\s-]*categor(?:y|ies)|items?))\b/i.test(
      msg,
    ) && !asksNewTicketExplicit;

  const isCatalogMoreSuggestionsFollowUp =
    /^(?:give\s+me\s+|show\s+|suggest\s+)?more(?:\s+(?:items?|sub[\s-]*categor(?:y|ies)|categor(?:y|ies)|suggestions?|ideas?))?[.!]*$/i.test(
      msg.trim(),
    ) &&
    /Suggested New (?:Subcategories|Items)/i.test(lastAssistantMsg);

  const asksCategoryCatalog =
    (isCatalogMoreSuggestionsFollowUp ||
      /\b(categories\s+(?:are\s+)?present|(?:show|list|get|display|give\s+me|what\s+are|which)\s+(?:me\s+)?(?:all\s+|available\s+|the\s+)?categories(?:\s+(?:exist|available|present))?|(?:give\s+me\s+|show\s+|list\s+|what\s+are\s+)?sub[\s-]*categories\s+(?:present\s+|available\s+|exist\s+)?(?:under|in|for)|suggest\s+(?:me\s+)?(?:the\s+)?(?:categor(?:y|ies)|sub[\s-]*categor(?:y|ies)|items?)|(?:give\s+me\s+|show\s+|list\s+)?items?\s+(?:present\s+|available\s+)?(?:under|in|for)|catalog)\b/i.test(
        msg,
      )) &&
    !asksNewTicketExplicit &&
    !/\b(tickets?|tkt-\d+|breakdown|by\s+categor(?:y|ies)|per\s+categor(?:y|ies)|most\s+tickets?)\b/i.test(msg);

  const asksMasterData = asksAdminMasterDataMgmt || asksCategoryCatalog;
  const asks7DayTrend =
    /\b(7[\s-]*day|seven[\s-]*day|last\s+7\s+days|past\s+7\s+days|daily\s+(?:ticket|creation|trend))\b/i.test(msg);

  const asksApprovalTrends =
    /\b(?:approval\s+(?:trends?|patterns?|stats|statistics|summary|overview|metrics|rate|breakdown)|approved\s+(?:vs|and)\s+rejected)\b/i.test(
      msg,
    );

  const isGeneralDashboardOrFilterQuery =
    asks7DayTrend ||
    asksApprovalTrends ||
    isTicketCreatorAggregationQuery ||
    /\b(?:all\s+(?:the\s+|my\s+)?tickets|my\s+tickets|dashboard|overview|statistics|stats|breakdown|by\s+(?:priority|status|category|categories|department|departments|dept|depts)|(?:critical|high|medium|low)[\s-]*priority|waiting\s+(?:for\s+)?approval|pending\s+approval|longest[\s-]*wait|approved\s+by)\b/i.test(
      msg,
    ) ||
    /\b(?:show|list|find|get|display|give\s+me)\b.*\btickets?\b/i.test(msg);

  // 1. Explicit ticket lookup (single or multiple TKT-xxx in message/history, or ticket_detail page)
  if (
    !isInsightExplainPrompt &&
    ((page === "ticket_detail" && ticketId && !isGeneralDashboardOrFilterQuery) || targetTicketIds.length > 0) &&
    !asksNotifications &&
    !asksEmployees &&
    !asksNewTicket &&
    !asksMasterData
  ) {
    const lookupIds = targetTicketIds.length > 0 ? targetTicketIds : [ticketId];
    if (!lookupIds[0] || typeof lookupIds[0] !== "string") {
      throw new ContextAccessError(400, "ticket_id is required for ticket_detail.");
    }
    const authorizedTickets = await ticketService.getAllTickets(role, employeeId);
    const list = Array.isArray(authorizedTickets) ? authorizedTickets : [];
    if (page === "ticket_detail" && targetTicketIds.length === 0) {
      const isAuthorized = list.some((t) => String(t.id) === String(lookupIds[0]));
      if (!isAuthorized) {
        throw new ContextAccessError(404, "Ticket not found or access denied.");
      }
      const ticket = await ticketService.getTicketById(lookupIds[0]);
      if (!ticket) {
        throw new ContextAccessError(404, "Ticket not found or access denied.");
      }
    }
    return await fetchAuthorizedMultipleTicketsContext(list, lookupIds);
  }

  // 2. Notifications module
  if (!isInsightExplainPrompt && (asksNotifications || (page === "notifications" && !asksNewTicketExplicit && !/\btickets?\b/i.test(msg)))) {
    return await fetchUserNotificationsSummary(employeeId, msg, conversationHistory);
  }

  // 3. Employees module (Admin only)
  if (!isInsightExplainPrompt && (asksEmployees || (page === "employees" && !asksNewTicketExplicit && !/\btickets?\b/i.test(msg)))) {
    if (role !== "Admin") {
      return {
        scope: "unauthorized",
        unauthorized_module: "employees",
        message: "You do not have permission to access employee directory data.",
      };
    }
    return await fetchEmployeesSummary();
  }

  // 4. Master Data & Category Catalog module
  if (!isInsightExplainPrompt && (asksAdminMasterDataMgmt || (page === "master_data" && !asksNewTicketExplicit && !/\btickets?\b/i.test(msg)))) {
    if (role !== "Admin") {
      return {
        scope: "unauthorized",
        unauthorized_module: "master_data",
        message: "Only Admin can access Master Data configuration.",
      };
    }
    return await fetchMasterDataCatalog();
  }
  if (!isInsightExplainPrompt && asksCategoryCatalog) {
    return role === "Admin" ? await fetchMasterDataCatalog() : await fetchPublicCategoryCatalog();
  }

  // 5. New Ticket drafting / categorization
  if (
    !isInsightExplainPrompt &&
    (asksNewTicket ||
      (page === "new_ticket" &&
        !isClearlyNonNewTicketQuery &&
        !/\b(my\s+tickets?|all\s+tickets?|tickets?|dashboard|trend|breakdown|(?:critical|high|medium|low)[\s-]*priority|categor(?:y|ies)|sub[\s-]*categor(?:y|ies)|departments?|pending|open|active|resolved|rejected|clarification)\b/i.test(
          msg,
        )))
  ) {
    return await fetchNewTicketCatalog(formState);
  }

  // 6. Ticket queries across My Tickets / All Tickets (with scope clarification for non-Employee roles)
  const isStaffRole = ["Approver", "Support Team", "Admin"].includes(role);
  const isInsightFollowUp =
    Boolean(insightContext) &&
    isGenuineFollowUpText(msg) &&
    !/\b(?:count|breakdown|by\s+priority|by\s+status|by\s+category|by\s+department|which\s+department)\b/i.test(
      msg,
    );
  const effectiveInsightExplain = isInsightExplainPrompt || isInsightFollowUp;
  const synthesizedInsightContext = (() => {
    if (!isInsightExplainPrompt) return null;
    if (/\bbottleneck/i.test(msg)) {
      return { type: "bottleneck", title: "Bottleneck insight", metric: "", summary: "", ticketIds: [] };
    }
    if (/\brepeated|recurring/i.test(msg)) {
      return { type: "repeated", title: "Repeated issues insight", metric: "", summary: "", ticketIds: [] };
    }
    if (/\bapproval\s+pattern/i.test(msg)) {
      return { type: "patterns", title: "Approval Patterns insight", metric: "", summary: "", ticketIds: [] };
    }
    if (/\burgent/i.test(msg)) {
      return { type: "urgent", title: "Urgent tickets insight", metric: "", summary: "", ticketIds: [] };
    }
    return { type: "trends", title: "Trends insight", metric: "", summary: "", ticketIds: [] };
  })();
  const activeInsightContext = effectiveInsightExplain
    ? insightContext || synthesizedInsightContext
    : null;

  const isRemainingReq = isShowRemainingReply(msg);
  const directScopeReply = isScopeSelectionReply(msg);

  let effectiveQueryText = msg;
  let resolvedScope = detectExplicitScopeInText(msg);

  if (effectiveInsightExplain && isStaffRole && !resolvedScope) {
    resolvedScope = page === "all_dashboard" ? "all" : "my";
  }

  // Compute pagination offset for "Show remaining tickets"
  let pageOffset = 0;
  if (isRemainingReq && Array.isArray(conversationHistory)) {
    let remainingSteps = 1;
    for (let i = conversationHistory.length - 1; i >= 0; i -= 1) {
      const turn = conversationHistory[i];
      if (turn?.role !== "user" || !turn.content) continue;
      if (isShowRemainingReply(turn.content)) {
        remainingSteps += 1;
        continue;
      }
      if (!isScopeSelectionReply(turn.content)) {
        effectiveQueryText = turn.content;
        break;
      }
    }
    pageOffset = remainingSteps * 10;
  } else if (directScopeReply && Array.isArray(conversationHistory)) {
    // If user just clicked/replied "My Tickets" or "All Tickets", restore their preceding ticket query
    for (let i = conversationHistory.length - 1; i >= 0; i -= 1) {
      const turn = conversationHistory[i];
      if (turn?.role === "user" && turn.content && !isScopeSelectionReply(turn.content)) {
        effectiveQueryText = turn.content;
        break;
      }
    }
  }

  // Preserve previously selected scope from conversation history ONLY for related follow-up questions
  const isRelatedFollowUp = isRemainingReq || isGenuineFollowUpText(msg);

  if (!resolvedScope && isStaffRole && isRelatedFollowUp && Array.isArray(conversationHistory)) {
    for (let i = conversationHistory.length - 1; i >= 0; i -= 1) {
      const turn = conversationHistory[i];
      if (turn?.role === "user" && turn.content) {
        const histScope = detectExplicitScopeInText(turn.content);
        if (histScope) {
          resolvedScope = histScope;
          break;
        }
      }
    }
  }

  // Ask for scope BEFORE retrieving/returning any tickets if ambiguous for Admin/Approver/Support Team
  if (isStaffRole && !resolvedScope && !asks7DayTrend && !effectiveInsightExplain) {
    return {
      scope: "clarify_scope",
      needs_scope_clarification: true,
      original_query: msg,
      scope_choices: ["My Tickets", "All Tickets"],
    };
  }

  const authorizedTickets = await ticketService.getAllTickets(role, employeeId);
  const list = Array.isArray(authorizedTickets) ? authorizedTickets : [];
  const myTickets = getRoleMyTickets(role, employeeId, list);

  let effectiveScope = "my_dashboard";
  let scopedList = myTickets;

  if (isStaffRole && resolvedScope === "all") {
    effectiveScope = "all_dashboard";
    scopedList = list;
  }

  const availableCategories = [...new Set(scopedList.map((t) => String(t.category || "Others")))];
  const availableSubCategories = [
    ...new Set(scopedList.map((t) => String(t.sub_category || "")).filter(Boolean)),
  ];
  const availableItems = [
    ...new Set(scopedList.map((t) => String(t.item || "")).filter(Boolean)),
  ];
  const availableDepartments = [
    ...new Set(scopedList.map((t) => String(t.creator_dept || t.byDept || "")).filter(Boolean)),
  ];
  const activeFilters = resolveCombinedFilters(
    conversationHistory,
    effectiveQueryText,
    availableCategories,
    availableDepartments,
    availableSubCategories,
    availableItems,
  );

  // If a term like "Finance" matches both a Category and a Department for staff roles, ask for clarification
  if (isStaffRole && activeFilters.ambiguous_cat_dept && !isRemainingReq) {
    const amb = activeFilters.ambiguous_cat_dept;
    return {
      scope: "clarify_scope",
      needs_scope_clarification: true,
      original_query: effectiveQueryText,
      scope_choices: [`${amb} (Category)`, `${amb} (Department)`],
    };
  }

  const hasActiveFilter = Boolean(
    activeFilters.priorities ||
      activeFilters.statuses ||
      activeFilters.category ||
      activeFilters.sub_category ||
      activeFilters.item ||
      activeFilters.department ||
      activeFilters.dateRange ||
      activeFilters.requester ||
      activeFilters.assignee ||
      activeFilters.exclude_priorities ||
      activeFilters.exclude_statuses ||
      activeFilters.exclude_categories ||
      activeFilters.exclude_sub_categories ||
      activeFilters.exclude_items ||
      activeFilters.exclude_departments ||
      activeFilters.exclude_ticket_ids ||
      activeFilters.search_topic ||
      activeFilters.sort_order,
  );
  let matchingTickets = hasActiveFilter
    ? applyCombinedFilters(scopedList, activeFilters)
    : scopedList;

  if (activeFilters.sort_order === "newest") {
    matchingTickets = [...matchingTickets].sort(
      (a, b) => new Date(b.created_at || 0).getTime() - new Date(a.created_at || 0).getTime(),
    );
  } else if (activeFilters.sort_order === "oldest") {
    matchingTickets = [...matchingTickets].sort(
      (a, b) => new Date(a.created_at || 0).getTime() - new Date(b.created_at || 0).getTime(),
    );
  }

  const isTrendInsight =
    effectiveInsightExplain &&
    (activeInsightContext?.type === "trends" ||
      /\b(?:trend|shifts?|volume|new activity|drop|vs|last 7 days)\b/i.test(msg));

  // For category-specific trend insight, filter both dailyTrend7d and supporting tickets to that category in the 7-day window
  let trendCategory = null;
  if (isTrendInsight) {
    const insightText = `${activeInsightContext?.title || ""} ${activeInsightContext?.summary || ""} ${msg}`.toLowerCase();
    trendCategory =
      availableCategories.find((cat) => {
        const cLow = cat.toLowerCase();
        if (insightText.includes(cLow)) return true;
        const firstWord = cLow.split(/[\s&]+/)[0];
        return firstWord && firstWord.length >= 3 && new RegExp(`\\b${firstWord}\\b`, "i").test(insightText);
      }) || null;
  }

  const trendSourceTickets = trendCategory
    ? scopedList.filter((t) => String(t.category || "Others").toLowerCase() === trendCategory.toLowerCase())
    : scopedList;

  const dailyTrend7d = asks7DayTrend || isTrendInsight ? computeDailyTrend7d(trendSourceTickets) : null;

  // Compute longest-waiting active ticket in the authorized scope (Stage Wait Duration, not Total Age)
  const activeForWait = [...matchingTickets]
    .filter((t) => !["Resolved", "Rejected"].includes(t.status))
    .sort((a, b) => {
      const ta = new Date(a.stage_entered_at || a.updated_at || a.created_at || 0).getTime();
      const tb = new Date(b.stage_entered_at || b.updated_at || b.created_at || 0).getTime();
      return ta - tb;
    });
  const longestWaitingTickets = activeForWait.slice(0, 10).map((t) => ({
    id: String(t.id),
    title: String(t.title || "").slice(0, 120),
    status: String(t.status || "Open"),
    stage_wait_duration: formatDurationFromHours(
      Math.max(
        0,
        (Date.now() -
          new Date(t.stage_entered_at || t.updated_at || t.created_at || Date.now()).getTime()) /
          3600000,
      ),
    ),
  }));
  const longestWaitingTicket = longestWaitingTickets[0] || null;
  const approvalSummary = asksApprovalTrends ? buildApprovalSummary(scopedList) : null;

  // Track resolved tickets missing a valid resolution date when filtering Resolved + dateRange
  const missingResolvedDateCount =
    Array.isArray(activeFilters.statuses) &&
    activeFilters.statuses.length === 1 &&
    activeFilters.statuses[0] === "Resolved" &&
    activeFilters.dateRange
      ? scopedList.filter((t) => t.status === "Resolved" && !getTicketResolvedAt(t)).length
      : 0;

  // Compute exact category-filtered 7-day vs prior-7-day comparison for trend insights
  let trendComparison = null;
  let cur7Tickets = [];
  if (isTrendInsight) {
    const now = new Date();
    const cur7Start = new Date(now.getTime() - 7 * 24 * 3600000);
    const prev7Start = new Date(now.getTime() - 14 * 24 * 3600000);
    cur7Tickets = trendSourceTickets.filter((t) => {
      if (!t.created_at) return false;
      const d = new Date(t.created_at);
      return !Number.isNaN(d.getTime()) && d >= cur7Start && d <= now;
    });
    const prev7Tickets = trendSourceTickets.filter((t) => {
      if (!t.created_at) return false;
      const d = new Date(t.created_at);
      return !Number.isNaN(d.getTime()) && d >= prev7Start && d < cur7Start;
    });
    const curCount = cur7Tickets.length;
    const prevCount = prev7Tickets.length;
    const pct = prevCount > 0 ? Math.round(((curCount - prevCount) / prevCount) * 1000) / 10 : null;
    trendComparison = {
      category: trendCategory || "All Categories",
      current_7d: curCount,
      previous_7d: prevCount,
      change_pct: pct,
      status_counts_7d: computeStatusCounts(cur7Tickets),
      priority_counts_7d: computePriorityCounts(cur7Tickets),
    };
  }

  const batchTickets = matchingTickets.slice(pageOffset, pageOffset + 10);
  const remainingCount = Math.max(0, matchingTickets.length - (pageOffset + batchTickets.length));

  // Enrich Explain Insight with ONLY the selected insight's authorized supporting tickets
  let insightSupportingTickets = [];
  let insightMetrics = null;
  if (effectiveInsightExplain) {
    let targetIds = [];
    if (isTrendInsight) {
      // Use the exact same 7-day category tickets counted in trendComparison,
      // falling back to the insight card's authorized ticketIds when 7-day window is empty.
      targetIds = cur7Tickets.slice(0, 10).map((t) => String(t.id));
      if (targetIds.length === 0 && Array.isArray(activeInsightContext?.ticketIds)) {
        targetIds = [...new Set(activeInsightContext.ticketIds)].slice(0, 10);
      }
      insightMetrics = {
        total_tickets: cur7Tickets.length,
        by_status: computeStatusCounts(cur7Tickets),
        by_priority: computePriorityCounts(cur7Tickets),
      };
    } else {
      const requestedIds = Array.isArray(activeInsightContext?.ticketIds)
        ? activeInsightContext.ticketIds
        : [];
      targetIds = [...new Set(requestedIds)].slice(0, 10);

      if (targetIds.length === 0 && ["bottleneck", "urgent"].includes(activeInsightContext?.type)) {
        targetIds = [...scopedList]
          .filter((t) => !["Resolved", "Rejected"].includes(t.status))
          .sort((a, b) => {
            const ta = new Date(a.stage_entered_at || a.updated_at || a.created_at || 0).getTime();
            const tb = new Date(b.stage_entered_at || b.updated_at || b.created_at || 0).getTime();
            return ta - tb;
          })
          .slice(0, 3)
          .map((t) => String(t.id));
      }
    }

    if (targetIds.length > 0) {
      const detailCtx = await fetchAuthorizedMultipleTicketsContext(scopedList, targetIds);
      if (Array.isArray(detailCtx.tickets_detail)) {
        insightSupportingTickets = detailCtx.tickets_detail;
      } else if (detailCtx.ticket) {
        insightSupportingTickets = [detailCtx.ticket];
      }
      if (!insightMetrics && insightSupportingTickets.length > 0) {
        insightMetrics = {
          total_tickets: insightSupportingTickets.length,
          by_status: computeStatusCounts(insightSupportingTickets),
          by_priority: computePriorityCounts(insightSupportingTickets),
        };
      }
    }
  }

  return {
    scope: effectiveScope,
    metrics:
      effectiveScope === "all_dashboard"
        ? {
            total_tickets: matchingTickets.length,
            active_tickets: matchingTickets.filter((t) => !["Resolved", "Rejected"].includes(t.status)).length,
            by_status: computeStatusCounts(matchingTickets),
            by_priority: computePriorityCounts(matchingTickets),
            by_category: computeCategoryCounts(matchingTickets),
            by_department: computeDepartmentCounts(matchingTickets),
            ...buildExtendedGroupMetrics(matchingTickets),
          }
        : buildMyDashboardMetrics(role, matchingTickets),
    active_filters: activeFilters,
    filtered_count: matchingTickets.length,
    page_offset: pageOffset,
    remaining_count: remainingCount,
    is_remaining_batch: isRemainingReq,
    is_insight_explain: effectiveInsightExplain,
    ...(directScopeReply && effectiveQueryText !== msg ? { original_query: effectiveQueryText } : {}),
    ...(activeInsightContext ? { insight_metadata: activeInsightContext } : {}),
    ...(trendCategory ? { insight_category: trendCategory } : {}),
    ...(trendComparison ? { trend_comparison: trendComparison } : {}),
    ...(longestWaitingTicket ? { longest_waiting_ticket: longestWaitingTicket } : {}),
    ...(longestWaitingTickets.length > 0 ? { longest_waiting_tickets: longestWaitingTickets } : {}),
    ...(approvalSummary ? { approval_summary: approvalSummary } : {}),
    ...(missingResolvedDateCount > 0 ? { missing_resolved_date_count: missingResolvedDateCount } : {}),
    ...(insightSupportingTickets.length > 0
      ? { insight_supporting_tickets: insightSupportingTickets }
      : {}),
    ...(insightMetrics ? { insight_metrics: insightMetrics } : {}),
    matching_tickets: batchTickets.map(compactTicket),
    ...(matchingTickets.length > 10
      ? { llm_tickets_context: matchingTickets.slice(0, 40).map(compactTicket) }
      : {}),
    remaining_ticket_ids: [],
    ...(dailyTrend7d ? { daily_trend_7d: dailyTrend7d } : {}),
  };
};
