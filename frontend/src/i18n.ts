import { computed, shallowRef } from "vue";
import { createI18n } from "vue-i18n";

import zh from "./locales/zh-CN.json" with { type: "json" };
import en from "./locales/en-US.json" with { type: "json" };

export const supportedLocales = ["zh-CN", "en-US"] as const;
export type SupportedLocale = (typeof supportedLocales)[number];
type LocalePreference = SupportedLocale | "auto";

const LOCALE_STORAGE_KEY = "tricycle.locale";

const messages = {
  "zh-CN": {
    ui: zh,
    app: {
      navigation: {
        reactions: "反应路径",
        topologies: "分子拓扑",
        geometry: "几何构象",
        artifacts: "原始文件",
        statistics: "分布统计",
        exports: "数据导出",
        organizations: "组织",
        projects: "项目",
        nexusx: "增强接口",
        account: "账户",
        login: "登录",
        logout: "退出登录",
        refresh: "刷新数据",
        apiDocs: "API 文档",
        currentProject: "当前项目",
        browseScope: "浏览范围",
        allProjects: "全部可读项目",
        publicProjects: "全部公开项目",
        wholeOrg: "整个组织",
        anonymous: "匿名访问",
        databaseUnavailable: "数据库不可用",
        connecting: "正在连接",
        accountNav: "账户导航",
        dataViews: "数据视图",
      },
      footer: {
        label: "网站信息",
        operator: "主办单位 {name}",
        contact: "联系邮箱 {email}",
        privacy: "隐私政策",
        terms: "使用条款",
        license: "软件许可",
      },
      locale: {
        label: "界面语言",
        auto: "跟随系统",
        zhCN: "中文",
        enUS: "English",
      },
    },
    common: {
      none: "—",
      first: "首页",
      last: "末页",
      previous: "上一页",
      next: "下一页",
      close: "关闭",
      page: "页码",
      jump: "跳转",
      loading: "正在加载",
      status: "状态",
    },
    pagination: {
      range: "{start}-{end} / {total}",
      empty: "0 / 0",
      cursorPage: "第 {page} 页",
      pageInput: "页码",
      jump: "跳转",
      pageSize: "每页数量",
      pageSizeMax: "最多 {max}",
    },
    auth: {
      eyebrow: "身份认证",
      title: "登录 {app}",
      description: "使用组织身份提供方登录或创建账户。首次登录后可创建组织和项目，也可以接受已有项目的邀请。",
      loginFailed: "登录失败：{error}",
      continue: "继续登录",
      publicBrowse: "浏览公开记录",
      developmentToken: "开发访问令牌",
      invalidToken: "令牌无效，请重试。",
      tokenUnavailable: "此服务尚未配置开发访问令牌。",
    },
    state: {
      workspace: "工作区",
      authentication: "身份认证",
      notFound: "页面不存在",
      page: "页面",
      authRequired: "请先完成身份认证后访问此页面。",
      pending: "此资源页面正在接入项目访问上下文和服务端查询。",
      login: "前往登录",
      backToWorkspace: "返回反应工作区",
    },
    upload: {
      diagnostics: "上传诊断",
      errorTitle: "上传错误",
      status: "状态",
      attempts: "尝试次数",
      message: "错误信息",
      previousBatch: "上一页",
      nextBatch: "下一页",
      refreshBatch: "刷新批次",
    },
    roles: {
      initial: "初始帧",
      intermediate: "优化中间帧",
      terminal: "终止帧",
      reactant: "反应物",
      reactant_complex: "反应物复合物",
      transition_state: "过渡态",
      product_complex: "产物复合物",
      product: "产物",
      supporting: "辅助证据",
      geometry_authority: "几何权威",
      thermochemistry_source: "热化学来源",
      single_point_energy: "单点能来源",
      dienophile: "亲双烯体",
      diene: "双烯体",
    },
    artifacts: {
      calculation_output: "计算输出",
      input: "输入文件",
      workflow_manifest: "工作流清单",
      auxiliary: "辅助文件",
    },
    statuses: {
      assigned: "已指认", unassigned: "未指认", conflict: "冲突", ambiguous: "不明确",
      unknown: "未知", sanitized: "已净化",
      available: "可用",
      unavailable: "不可用",
      pending: "等待解析",
      processing: "正在解析",
      queued: "等待",
      uploading: "上传中",
      parsing: "正在解析",
      succeeded: "成功",
      failed: "失败",
      partial: "部分成功",
      filtered: "已过滤（无计算帧）",
      cancelled: "已取消",
      converged: "已收敛",
      not_converged: "未收敛",
      complete: "完成",
      normal: "正常",
      ok: "正常",
      error: "错误",
    },
  },
  "en-US": {
    ui: en satisfies Record<keyof typeof zh, string>,
    app: {
      navigation: {
        reactions: "Reaction paths",
        topologies: "Molecular topologies",
        geometry: "Geometries",
        artifacts: "Raw files",
        statistics: "Statistics",
        exports: "Data exports",
        organizations: "Organizations",
        projects: "Projects",
        nexusx: "NexusX",
        account: "Account",
        login: "Sign in",
        logout: "Sign out",
        refresh: "Refresh data",
        apiDocs: "API docs",
        currentProject: "Current project",
        browseScope: "Browse scope",
        allProjects: "All readable projects",
        publicProjects: "All public projects",
        wholeOrg: "Entire organization",
        anonymous: "Anonymous",
        databaseUnavailable: "Database unavailable",
        connecting: "Connecting",
        accountNav: "Account navigation",
        dataViews: "Data views",
      },
      footer: {
        label: "Site information",
        operator: "Operated by {name}",
        contact: "Contact {email}",
        privacy: "Privacy policy",
        terms: "Terms of use",
        license: "Software licenses",
      },
      locale: {
        label: "Language",
        auto: "System",
        zhCN: "中文",
        enUS: "English",
      },
    },
    common: {
      none: "—",
      first: "First page",
      last: "Last page",
      previous: "Previous page",
      next: "Next page",
      close: "Close",
      page: "Page",
      jump: "Go",
      loading: "Loading",
      status: "Status",
    },
    pagination: {
      range: "{start}-{end} / {total}",
      empty: "0 / 0",
      cursorPage: "Page {page}",
      pageInput: "Page",
      jump: "Go",
      pageSize: "Rows per page",
      pageSizeMax: "max {max}",
    },
    auth: {
      eyebrow: "Authentication",
      title: "Sign in to {app}",
      description: "Sign in or create an account with your organization's identity provider. After the first sign-in you can create organizations and projects, or accept an invitation to an existing project.",
      loginFailed: "Sign-in failed: {error}",
      continue: "Continue",
      publicBrowse: "Browse public records",
      developmentToken: "Development access token",
      invalidToken: "Invalid access token. Try again.",
      tokenUnavailable: "Development login is not configured.",
    },
    state: {
      workspace: "Workspace",
      authentication: "Authentication",
      notFound: "Page not found",
      page: "Page",
      authRequired: "Complete authentication before accessing this page.",
      pending: "This resource page is being connected to project access context and server-side queries.",
      login: "Sign in",
      backToWorkspace: "Back to reaction workspace",
    },
    upload: {
      diagnostics: "Upload diagnostics",
      errorTitle: "Upload error",
      status: "Status",
      attempts: "Attempts",
      message: "Error message",
      previousBatch: "Previous page",
      nextBatch: "Next page",
      refreshBatch: "Refresh batch",
    },
    roles: {
      initial: "Initial frame",
      intermediate: "Optimization intermediate",
      terminal: "Terminal frame",
      reactant: "Reactant",
      reactant_complex: "Reactant complex",
      transition_state: "Transition state",
      product_complex: "Product complex",
      product: "Product",
      supporting: "Supporting evidence",
      geometry_authority: "Geometry authority",
      thermochemistry_source: "Thermochemistry source",
      single_point_energy: "Single-point energy source",
      dienophile: "Dienophile",
      diene: "Diene",
    },
    artifacts: {
      calculation_output: "Calculation output",
      input: "Input file",
      workflow_manifest: "Workflow manifest",
      auxiliary: "Auxiliary file",
    },
    statuses: {
      assigned: "Assigned", unassigned: "Unassigned", conflict: "Conflict", ambiguous: "Ambiguous",
      unknown: "Unknown", sanitized: "Sanitized",
      available: "Available",
      unavailable: "Unavailable",
      pending: "Waiting to parse",
      processing: "Parsing",
      queued: "Queued",
      uploading: "Uploading",
      parsing: "Parsing",
      succeeded: "Succeeded",
      failed: "Failed",
      partial: "Partially succeeded",
      filtered: "Filtered (no calculation frames)",
      cancelled: "Cancelled",
      converged: "Converged",
      not_converged: "Not converged",
      complete: "Complete",
      normal: "Normal",
      ok: "OK",
      error: "Error",
    },
  },
} as const;

function isSupportedLocale(value: string | null | undefined): value is SupportedLocale {
  return value !== undefined && value !== null && supportedLocales.includes(value as SupportedLocale);
}

export function matchLocale(languages: readonly string[]): SupportedLocale {
  for (const language of languages) {
    const primary = language.toLowerCase().split(/[-_]/, 1)[0];
    if (primary === "zh") return "zh-CN";
    if (primary === "en") return "en-US";
  }
  return "en-US";
}

function systemLocale(): SupportedLocale {
  if (typeof window === "undefined") return "zh-CN";
  const { languages, language } = window.navigator;
  return matchLocale(languages?.length ? languages : [language]);
}

function readPreference(): LocalePreference {
  if (typeof window === "undefined") return "auto";
  try {
    const saved = window.localStorage.getItem(LOCALE_STORAGE_KEY);
    return isSupportedLocale(saved) ? saved : "auto";
  } catch {
    return "auto";
  }
}

const preference = shallowRef<LocalePreference>(readPreference());
const resolvedLocale = () => preference.value === "auto" ? systemLocale() : preference.value;

export const i18n = createI18n({
  legacy: false,
  locale: resolvedLocale(),
  fallbackLocale: "zh-CN",
  messages,
  globalInjection: true,
  missingWarn: false,
  fallbackWarn: false,
});

export function refreshLocale(): void {
  const locale = resolvedLocale();
  i18n.global.locale.value = locale;
  if (typeof document !== "undefined") document.documentElement.lang = locale;
}

export function setLocale(value: LocalePreference): void {
  preference.value = value;
  refreshLocale();
  if (typeof window === "undefined") return;
  try {
    if (value === "auto") window.localStorage.removeItem(LOCALE_STORAGE_KEY);
    else window.localStorage.setItem(LOCALE_STORAGE_KEY, value);
  } catch {
    // The choice still applies to this page when storage is unavailable.
  }
}

export const selectedLocale = computed({ get: () => preference.value, set: setLocale });

export function currentLocale(): SupportedLocale {
  const value = i18n.global.locale.value;
  return isSupportedLocale(value) ? value : "zh-CN";
}

// Keep the same reactive locale in templates, query option getters and formatters.
export type UiKey = keyof typeof zh;
export function ui(key: UiKey, ...values: unknown[]): string {
  return i18n.global.t(`ui.${key}`, values);
}

if (typeof document !== "undefined") document.documentElement.lang = currentLocale();

// Resolve app messages at display time. Server messages are already plain strings.
export function useMessage<T extends string | null>(initial: T) {
  type Message = string | T;
  const source = shallowRef<Message | (() => Message)>(initial);
  return computed<Message, Message | (() => Message)>({
    get: () => typeof source.value === "function" ? source.value() : source.value,
    set: (message) => { source.value = message; },
  });
}
