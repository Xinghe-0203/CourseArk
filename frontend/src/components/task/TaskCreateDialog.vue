<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import {
  AlertCircle,
  BookOpen,
  CalendarClock,
  ChevronDown,
  ClipboardList,
  Clock4,
  FileCheck2,
  GraduationCap,
  Loader2,
  Plus,
  RefreshCw,
  Users,
} from "lucide-vue-next";
import { api, describeError } from "../../api";
import { examUrlError, matchesExamSession, prefilledCourse } from "../../catalog";
import { useCourseCatalog, type CatalogTarget } from "../../useCourseCatalog";
import { closeCreate, loadSettings, navigate, refresh, state } from "../../store";
import { toast } from "../../services/toast";
import { date, featureOptions, fromLocalInput, loginState } from "../../format";
import Callout from "../ui/Callout.vue";
import EmptyState from "../ui/EmptyState.vue";
import ModalShell from "../ui/ModalShell.vue";
import StatusPill from "../ui/StatusPill.vue";
import type { AccountWorkspace, CatalogItem, Course, SelectionParams } from "../../types";

const emit = defineEmits<{ (e: "close"): void }>();

const workspaces = ref<AccountWorkspace[]>([]);
const loading = ref(true);
const loadError = ref("");
const submitting = ref(false);

const feature = ref(String(state.createPrefill?.feature || "course_all"));
const selectedAccounts = ref<string[]>([]);
const selectedCourses = ref<string[]>([]);
const scope = ref<"all" | "selected" | "url">("all");
const examUrl = ref("");
const scheduleMode = ref<"now" | "later">("now");
const scheduleAt = ref("");
const note = ref("");

// 高级选项（只提交用户真正改过的值）
const overrides = reactive({
  videoMode: "" as "" | "instant" | "real_time" | "hybrid",
  videoWorkers: null as number | null,
  randomProgress: null as boolean | null,
  answerMode: "" as "" | "ai" | "manual",
  noAnswerAction: "" as "" | "skip" | "random",
  submitDelay: null as number | null,
  autoSubmit: null as boolean | null,
});

const presets = ref<{ id: string; name: string; params: Record<string, unknown> }[]>([]);
const presetName = ref("");
const presetId = ref("");

const features = featureOptions;
const featureLabel = computed(() => features.find((item) => item.key === feature.value)?.label || "");

function courseKey(accountId: string, course: Course): string {
  return [accountId, course.course_id, course.class_id].join(":");
}

const selectedAccountWorkspaces = computed(() =>
  workspaces.value.filter((item) => selectedAccounts.value.includes(item.account.id)),
);

const courseOptions = computed(() =>
  selectedAccountWorkspaces.value.flatMap((workspace) =>
    workspace.courses.map((course) => ({
      workspace,
      course,
      key: courseKey(workspace.account.id, course),
    })),
  ),
);

const chosenCourses = computed(() =>
  courseOptions.value.filter((option) => selectedCourses.value.includes(option.key)),
);

const exactlyOneCourse = computed(() => chosenCourses.value.length === 1);
const needsSingleCourse = computed(() => feature.value !== "course_all" && scope.value !== "all");

watch(feature, (next) => {
  if (next === "course_all" || (next !== "exam" && scope.value === "url")) scope.value = "all";
});

const catalogTarget = computed<CatalogTarget | null>(() => {
  if (scope.value !== "selected" || !exactlyOneCourse.value || feature.value === "course_all") return null;
  const { workspace, course } = chosenCourses.value[0];
  return {
    accountId: workspace.account.id,
    courseId: course.course_id,
    classId: course.class_id,
    kind: feature.value === "exam" ? "exam" : "work",
  };
});
const { catalog, catalogLoading, catalogError, catalogSelected, loadCatalog } = useCourseCatalog(catalogTarget);

const scheduleStamp = computed(() => (scheduleMode.value === "later" ? fromLocalInput(scheduleAt.value) : 0));

function toggleAccount(accountId: string) {
  if (selectedAccounts.value.includes(accountId)) {
    if (state.createPrefill?.accountId === accountId) examUrl.value = "";
    selectedAccounts.value = selectedAccounts.value.filter((id) => id !== accountId);
    selectedCourses.value = selectedCourses.value.filter((key) => !key.startsWith(accountId + ":"));
  } else {
    selectedAccounts.value = [...selectedAccounts.value, accountId];
  }
}

function toggleCourse(key: string) {
  if (selectedCourses.value.includes(key)) {
    selectedCourses.value = selectedCourses.value.filter((item) => item !== key);
  } else {
    selectedCourses.value = [...selectedCourses.value, key];
  }
}

function toggleAccountCourses(workspace: AccountWorkspace) {
  const openCourses = workspace.courses.filter((course) => course.if_open);
  const keys = openCourses.map((course) => courseKey(workspace.account.id, course));
  const allSelected = keys.every((key) => selectedCourses.value.includes(key));
  if (allSelected) {
    selectedCourses.value = selectedCourses.value.filter((key) => !keys.includes(key));
  } else {
    selectedCourses.value = [...new Set([...selectedCourses.value, ...keys])];
  }
}

function accountAllSelected(workspace: AccountWorkspace): boolean {
  const openCourses = workspace.courses.filter((course) => course.if_open);
  return (
    openCourses.length > 0 &&
    openCourses.every((course) => selectedCourses.value.includes(courseKey(workspace.account.id, course)))
  );
}

function toggleCatalogItem(id: string) {
  catalogSelected.value = catalogSelected.value.includes(id)
    ? catalogSelected.value.filter((item) => item !== id)
    : [...catalogSelected.value, id];
}

const selectionParams = computed<SelectionParams | null>(() => {
  if (!needsSingleCourse.value) return null;
  if (scope.value === "selected") return { mode: "selected", ids: catalogSelected.value };
  return { mode: "all", ids: [] };
});

const blockReason = computed(() => {
  if (!workspaces.value.length) return "还没有可用的账号，请先在「账号」页添加账号";
  if (!selectedAccounts.value.length) return "请选择至少一个账号";
  if (!chosenCourses.value.length) return "请选择至少一门课程";
  if (needsSingleCourse.value && !exactlyOneCourse.value) {
    return "按条目选择或按答题页地址作答时，只能选择一门课程";
  }
  if (scope.value === "url" && feature.value === "exam") {
    const { workspace, course } = chosenCourses.value[0];
    const prefill = state.createPrefill;
    if (prefill?.examUrl && prefill.examUrl === examUrl.value.trim() && !matchesExamSession(prefill, workspace.account))
      return "该地址仅限验证时的账号使用，请重新验证登录";
    const error = examUrlError(examUrl.value, course);
    if (error) return error;
  }
  if (scope.value === "selected" && needsSingleCourse.value) {
    if (catalogLoading.value) return "正在读取目录，请稍候";
    if (catalogError.value) return "考试/作业列表读取失败，请重试或改用「全部待做」";
    if (!catalogSelected.value.length) return "请至少勾选一项，或切换回「全部待做」";
  }
  if (scheduleMode.value === "later") {
    if (!scheduleAt.value) return "请选择定时开始的时间";
    if (scheduleStamp.value < Date.now() / 1000 + 30) return "定时开始时间需要比现在至少晚 30 秒";
  }
  return "";
});

const targetCount = computed(() => chosenCourses.value.length);

async function submit() {
  if (blockReason.value || submitting.value) return;
  submitting.value = true;
  try {
    const params: Record<string, unknown> = {};
    if (feature.value === "course_all") {
      const video: Record<string, unknown> = {};
      if (overrides.videoMode) video.mode = overrides.videoMode;
      if (overrides.videoWorkers !== null) video.max_workers = overrides.videoWorkers;
      if (overrides.randomProgress !== null) video.random_progress = overrides.randomProgress;
      if (Object.keys(video).length) params.video = video;
    }
    const answer: Record<string, unknown> = {};
    if (overrides.answerMode) answer.mode = overrides.answerMode;
    if (overrides.noAnswerAction) answer.no_answer_action = overrides.noAnswerAction;
    if (overrides.submitDelay !== null) answer.submit_delay = overrides.submitDelay;
    if (overrides.autoSubmit !== null) answer.auto_submit = overrides.autoSubmit;
    if (Object.keys(answer).length) params.answer = answer;
    if (selectionParams.value) params.selection = selectionParams.value;
    if (feature.value === "exam" && scope.value === "url") {
      params.exam = { url: examUrl.value.trim() };
    }

    const result = await api.runs.create({
      feature: feature.value,
      targets: chosenCourses.value.map((option) => ({
        account_id: option.workspace.account.id,
        course_id: option.course.course_id,
        class_id: option.course.class_id,
        cpi: option.course.cpi,
        course_name: option.course.name,
      })),
      params,
      note: note.value.trim(),
      not_before: scheduleStamp.value || undefined,
    });
    const scheduled = result.not_before ? `，将于 ${date(result.not_before)} 自动开始` : "";
    toast.success(`已创建 ${result.count} 个任务${scheduled}`, {
      action: { label: "查看任务", run: () => navigate("tasks", { tab: "active" }) },
      duration: 7000,
    });
    await refresh();
    emit("close");
  } catch (error) {
    toast.error(describeError(error));
  } finally {
    submitting.value = false;
  }
}

function defaultsVideo() {
  return state.settings.defaults?.video || ({} as { mode?: string; max_workers?: number; random_progress?: boolean });
}
function defaultsAnswer() {
  return state.settings.defaults?.answer || ({} as { mode?: string; submit_delay?: number; auto_submit?: boolean; no_answer_action?: string });
}

const videoModeLabel = computed(() => {
  const mode = defaultsVideo().mode || "hybrid";
  return ({ instant: "快速完成", real_time: "按真实时长", hybrid: "先快速、失败再真实" } as Record<string, string>)[mode] || mode;
});

onMounted(async () => {
  await loadSettings().catch(() => undefined);
  try {
    const data = await api.workspace();
    workspaces.value = data.items;
    const prefill = state.createPrefill || {};
    const enabled = workspaces.value.filter((item) => item.account.enabled);
    if (prefill.accountId && enabled.some((item) => item.account.id === prefill.accountId)) {
      selectedAccounts.value = [prefill.accountId];
      if (prefill.courseId) {
        const workspace = enabled.find((item) => item.account.id === prefill.accountId)!;
        const course = prefilledCourse(workspace.courses, prefill);
        if (course) selectedCourses.value = [courseKey(workspace.account.id, course)];
      }
    } else if (enabled.length === 1) {
      selectedAccounts.value = [enabled[0]!.account.id];
    }
    if (prefill.examUrl) {
      scope.value = "url";
      const target = chosenCourses.value[0];
      if (target && matchesExamSession(prefill, target.workspace.account)) {
        examUrl.value = prefill.examUrl;
      } else {
        toast.warning("验证账号、会话或班级已变化，请核对后重新打开验证窗");
      }
    }
    presets.value = (await api.presets.list().catch(() => ({ items: [] }))).items;
  } catch (error) {
    loadError.value = describeError(error);
  } finally {
    loading.value = false;
  }
});

function applyPreset() {
  const preset = presets.value.find((item) => item.id === presetId.value);
  if (!preset) return;
  const params = preset.params || {};
  const video = (params.video || {}) as Record<string, unknown>;
  const answer = (params.answer || {}) as Record<string, unknown>;
  overrides.videoMode = (video.mode as typeof overrides.videoMode) || "";
  overrides.videoWorkers = typeof video.max_workers === "number" ? video.max_workers : null;
  overrides.randomProgress = typeof video.random_progress === "boolean" ? video.random_progress : null;
  overrides.answerMode = (answer.mode as typeof overrides.answerMode) || "";
  overrides.noAnswerAction = (answer.no_answer_action as typeof overrides.noAnswerAction) || "";
  overrides.submitDelay = typeof answer.submit_delay === "number" ? answer.submit_delay : null;
  overrides.autoSubmit = typeof answer.auto_submit === "boolean" ? answer.auto_submit : null;
  toast.info(`已载入预设「${preset.name}」`);
}

async function savePreset() {
  const name = presetName.value.trim();
  if (!name) {
    toast.warning("请先填写预设名称");
    return;
  }
  const video: Record<string, unknown> = {};
  if (overrides.videoMode) video.mode = overrides.videoMode;
  if (overrides.videoWorkers !== null) video.max_workers = overrides.videoWorkers;
  if (overrides.randomProgress !== null) video.random_progress = overrides.randomProgress;
  const answer: Record<string, unknown> = {};
  if (overrides.answerMode) answer.mode = overrides.answerMode;
  if (overrides.noAnswerAction) answer.no_answer_action = overrides.noAnswerAction;
  if (overrides.submitDelay !== null) answer.submit_delay = overrides.submitDelay;
  if (overrides.autoSubmit !== null) answer.auto_submit = overrides.autoSubmit;
  const created = await api.presets.create({ name, params: { video, answer } });
  presets.value = [...presets.value, created];
  presetName.value = "";
  toast.success(`已保存预设「${created.name}」`);
}

function statusOf(item: CatalogItem): string {
  return item.status || "";
}

function isDone(item: CatalogItem): boolean {
  return item.valid === false;
}
</script>

<template>
  <ModalShell
    title="新建任务"
    :subtitle="'选择多个账号的多门课程，每门课程创建一个任务'"
    size="wide"
    @close="closeCreate"
  >
    <div v-if="loading" class="loading-inline" style="padding: 20px">
      <span class="loading-dot" />正在读取账号与课程…
    </div>

    <div v-else-if="loadError" class="stack" style="padding: 20px">
      <Callout level="error" title="账号与课程读取失败">{{ loadError }}</Callout>
      <button class="btn secondary" @click="emit('close')">关闭</button>
    </div>

    <div v-else class="stack" style="gap: 22px">
      <!-- 1 做什么 -->
      <section class="step">
        <div class="step-title"><span class="step-no">1</span>要做什么</div>
        <div class="feature-grid">
          <button
            v-for="item in features"
            :key="item.key"
            class="feature-card"
            :class="{ on: feature === item.key }"
            @click="feature = item.key"
          >
            <component
              :is="item.key === 'course_all' ? BookOpen : item.key === 'independent_homework' ? ClipboardList : FileCheck2"
              :size="18"
            />
            <b>{{ item.label }}</b>
            <small>{{ item.description }}</small>
          </button>
        </div>
      </section>

      <!-- 2 为哪些课程 -->
      <section class="step">
        <div class="step-title"><span class="step-no">2</span>为哪些课程</div>
        <div v-if="!workspaces.length">
          <EmptyState
            title="还没有添加账号"
            hint="先在「账号」页添加学习通账号，验证登录并同步课程后再创建任务。"
          >
            <template #icon><Users :size="18" /></template>
            <button class="btn primary" @click="emit('close'); navigate('accounts')">去添加账号</button>
          </EmptyState>
        </div>
        <div v-else class="stack">
          <div class="row wrap">
            <button
              v-for="workspace in workspaces"
              :key="workspace.account.id"
              class="chip account-chip"
              :class="{ on: selectedAccounts.includes(workspace.account.id), off: !workspace.account.enabled }"
              :disabled="!workspace.account.enabled"
              :title="workspace.account.enabled ? '' : '账号已停用，不能创建任务'"
              @click="toggleAccount(workspace.account.id)"
            >
              <Users :size="12" />
              {{ workspace.account.label || workspace.account.username_masked || workspace.account.username }}
              <span
                class="dot"
                :style="{
                  background:
                    workspace.account.login_state === 'ok'
                      ? 'var(--success)'
                      : workspace.account.login_state === 'failed'
                        ? 'var(--danger)'
                        : 'var(--text-muted)',
                }"
              />
            </button>
          </div>

          <div v-if="!selectedAccounts.length" class="callout info">
            <span>选择一个或多个账号，下面会列出它们的课程。</span>
          </div>

          <div v-else class="stack" style="gap: 10px">
            <div v-for="workspace in selectedAccountWorkspaces" :key="workspace.account.id" class="course-group">
              <div class="row between">
                <div class="row" style="gap: 8px">
                  <GraduationCap :size="15" />
                  <b>{{ workspace.account.label || workspace.account.username_masked }}</b>
                  <StatusPill
                    :tone="loginState(workspace.account).tone"
                    :label="loginState(workspace.account).text"
                    :dot="false"
                  />
                </div>
                <button class="btn link small" @click="toggleAccountCourses(workspace)">
                  {{ accountAllSelected(workspace) ? "取消全选" : "全选可学课程" }}
                </button>
              </div>
              <div v-if="!workspace.courses.length" class="callout warning">
                <span>这个账号还没有课程。请到「账号」页点「同步课程」；若同步失败，先验证登录。</span>
              </div>
              <div v-else class="course-list">
                <label
                  v-for="course in workspace.courses"
                  :key="courseKey(workspace.account.id, course)"
                  class="course-row"
                  :class="{
                    checked: selectedCourses.includes(courseKey(workspace.account.id, course)),
                    disabled: !course.if_open,
                  }"
                >
                  <input
                    class="check"
                    type="checkbox"
                    :checked="selectedCourses.includes(courseKey(workspace.account.id, course))"
                    :disabled="!course.if_open"
                    @change="toggleCourse(courseKey(workspace.account.id, course))"
                  />
                  <span class="grow ellipsis">{{ course.name }}</span>
                  <span v-if="course.class_id" class="tiny muted nowrap">班级 {{ course.class_id }}</span>
                  <span class="tiny muted nowrap">{{ course.author }}</span>
                  <span v-if="!course.if_open" class="pill tone-muted">已关闭</span>
                  <span v-else class="tiny muted nowrap">任务点 {{ course.mission_fn }}/{{ course.mission_all }}</span>
                </label>
              </div>
            </div>
            <div class="small secondary">
              已选 <b>{{ targetCount }}</b> 门课程（{{ selectedAccounts.length }} 个账号）
              <span v-if="targetCount > 1" class="muted">，将创建 {{ targetCount }} 个任务</span>
            </div>
          </div>
        </div>
      </section>

      <!-- 3 范围（作业/考试） -->
      <section v-if="feature !== 'course_all'" class="step">
        <div class="step-title"><span class="step-no">3</span>做哪些{{ feature === "exam" ? "考试" : "作业" }}</div>
        <div class="segmented" role="group" aria-label="作答范围">
          <button :class="{ on: scope === 'all' }" @click="scope = 'all'">全部待做</button>
          <button :class="{ on: scope === 'selected' }" @click="scope = 'selected'">
            选择具体条目
          </button>
          <button v-if="feature === 'exam'" :class="{ on: scope === 'url' }" @click="scope = 'url'">
            按答题页地址
          </button>
        </div>

        <div v-if="scope === 'url'" class="stack" style="margin-top: 10px">
          <div class="field">
            <label for="exam-url">考试答题页地址</label>
            <input
              id="exam-url"
              v-model="examUrl"
              class="input"
              placeholder="https://mooc1.chaoxing.com/...reVersionTestStartNew...&enc=..."
            />
            <span class="hint">
              在学习通里打开该场考试，复制答题页完整地址；需要已选好这门考试对应的课程（只能选一门）。
            </span>
          </div>
        </div>

        <div v-if="scope === 'selected'" class="stack" style="margin-top: 10px">
          <div v-if="!exactlyOneCourse" class="callout warning">
            <span>「选择具体条目」一次只能对一门课程设置，因为每门课的条目不同。请只选一门课程，或改用「全部待做」。</span>
          </div>
          <template v-else>
            <div class="row between">
              <span class="small muted">
                {{ chosenCourses[0]?.workspace.account.label }} · {{ chosenCourses[0]?.course.name }}
              </span>
              <button class="btn sm secondary" :disabled="catalogLoading" @click="loadCatalog(true)">
                <RefreshCw :size="13" :class="{ spin: catalogLoading }" />刷新列表
              </button>
            </div>
            <div v-if="catalogLoading" class="loading-inline"><span class="loading-dot" />正在读取列表…</div>
            <Callout v-else-if="catalogError" level="error" title="列表读取失败">{{ catalogError }}</Callout>
            <div v-else-if="catalog" class="catalog-list">
              <Callout v-if="catalog.error" level="warning" title="刷新失败，当前显示上次的目录">
                {{ catalog.error }}
              </Callout>
              <div v-if="!catalog.items.length" class="callout info">
                <span>没有待做的条目。</span>
              </div>
              <label
                v-for="item in catalog.items"
                :key="item.id"
                class="course-row"
                :class="{ checked: catalogSelected.includes(item.id), disabled: isDone(item) }"
              >
                <input
                  class="check"
                  type="checkbox"
                  :checked="catalogSelected.includes(item.id)"
                  :disabled="isDone(item)"
                  @change="toggleCatalogItem(item.id)"
                />
                <span class="grow ellipsis">{{ item.title }}</span>
                <span v-if="statusOf(item)" class="tiny muted nowrap">{{ statusOf(item) }}</span>
                <span v-if="isDone(item)" class="pill tone-muted">已完成/已过期</span>
              </label>
              <div class="tiny muted">
                已勾选 {{ catalogSelected.length }} 项（共 {{ (catalog.items || []).filter((item) => !isDone(item)).length }} 项可做）
              </div>
            </div>
            <div v-else class="callout info"><span>正在准备列表…</span></div>
          </template>
        </div>
      </section>

      <!-- 4 开始时间 -->
      <section class="step">
        <div class="step-title"><span class="step-no">{{ feature === "course_all" ? 3 : 4 }}</span>什么时候开始</div>
        <div class="row wrap" style="gap: 12px">
          <div class="segmented" role="group" aria-label="开始时间">
            <button :class="{ on: scheduleMode === 'now' }" @click="scheduleMode = 'now'">
              <Clock4 :size="13" /> 立即排队
            </button>
            <button :class="{ on: scheduleMode === 'later' }" @click="scheduleMode = 'later'">
              <CalendarClock :size="13" /> 定时开始
            </button>
          </div>
          <input
            v-if="scheduleMode === 'later'"
            v-model="scheduleAt"
            type="datetime-local"
            class="input"
            style="width: 220px"
          />
        </div>
        <p class="tiny muted" style="margin-top: 6px">
          任务会先排队，按「先创建先执行」的顺序开始；同一账号同一时间只执行一个任务。
        </p>
      </section>

      <!-- 5 备注 -->
      <section class="step">
        <div class="step-title"><span class="step-no">{{ feature === "course_all" ? 4 : 5 }}</span>备注（可选）</div>
        <input
          v-model="note"
          class="input"
          maxlength="80"
          placeholder="例如：晚自习补第一章；这条备注会显示在任务列表里"
        />
      </section>

      <!-- 6 高级选项 -->
      <details class="advanced">
        <summary class="row" style="gap: 8px; cursor: pointer">
          <ChevronDown :size="14" />
          <span class="small">高级选项（本次任务的参数，影响所有选中的课程）</span>
        </summary>
        <div class="stack" style="margin-top: 12px; gap: 14px">
          <div v-if="feature === 'course_all'" class="grid-3">
            <div class="field">
              <label>视频播放方式</label>
              <select v-model="overrides.videoMode" class="select">
                <option value="">默认（{{ videoModeLabel }}）</option>
                <option value="hybrid">先快速、失败再真实</option>
                <option value="instant">快速完成</option>
                <option value="real_time">按真实时长</option>
              </select>
            </div>
            <div class="field">
              <label>同时播放的视频数</label>
              <input
                v-model.number="overrides.videoWorkers"
                class="input"
                type="number"
                min="1"
                max="200"
                :placeholder="`默认 ${defaultsVideo().max_workers ?? 8}`"
              />
            </div>
            <div class="field">
              <label>进度随机推进</label>
              <div class="row" style="height: 32px">
                <label class="switch">
                  <input
                    type="checkbox"
                    :checked="overrides.randomProgress === null ? defaultsVideo().random_progress ?? true : overrides.randomProgress"
                    @change="overrides.randomProgress = ($event.target as HTMLInputElement).checked"
                  />
                  <span class="track" />
                  <span class="switch-hint">{{ overrides.randomProgress === null ? "默认" : "本次任务" }}</span>
                </label>
              </div>
            </div>
          </div>

          <div class="grid-3">
            <div class="field">
              <label>答题方式</label>
              <select v-model="overrides.answerMode" class="select">
                <option value="">默认（{{ defaultsAnswer().mode === "manual" ? "手动" : "AI" }}）</option>
                <option value="ai">AI 作答</option>
                <option value="manual">手动（只提交已有缓存）</option>
              </select>
            </div>
            <div class="field">
              <label>没有可靠答案时</label>
              <select v-model="overrides.noAnswerAction" class="select">
                <option value="">
                  默认（{{ defaultsAnswer().no_answer_action === "random" ? "随机选择" : "跳过" }}）
                </option>
                <option value="skip">跳过</option>
                <option value="random">随机选择</option>
              </select>
            </div>
            <div class="field">
              <label>提交前等待（秒）</label>
              <input
                v-model.number="overrides.submitDelay"
                class="input"
                type="number"
                min="0"
                max="600"
                :placeholder="`默认 ${defaultsAnswer().submit_delay ?? 2}`"
              />
            </div>
          </div>

          <div class="field">
            <label>自动提交</label>
            <div class="row" style="height: 32px">
              <label class="switch">
                <input
                  type="checkbox"
                  :checked="overrides.autoSubmit === null ? defaultsAnswer().auto_submit ?? true : overrides.autoSubmit"
                  @change="overrides.autoSubmit = ($event.target as HTMLInputElement).checked"
                />
                <span class="track" />
                <span class="switch-hint">{{ overrides.autoSubmit === null ? "默认" : "本次任务" }}</span>
              </label>
            </div>
          </div>

          <div class="divider" />

          <div class="row wrap" style="gap: 8px">
            <select v-model="presetId" class="select" style="width: auto; min-width: 180px">
              <option value="">载入参数预设…</option>
              <option v-for="preset in presets" :key="preset.id" :value="preset.id">{{ preset.name }}</option>
            </select>
            <button class="btn sm secondary" :disabled="!presetId" @click="applyPreset">载入</button>
            <input v-model="presetName" class="input" style="width: 180px" placeholder="预设名称" />
            <button class="btn sm secondary" @click="savePreset">
              <Plus :size="13" />保存为预设
            </button>
          </div>
        </div>
      </details>
    </div>

    <template #footer>
      <div class="row between w-100">
        <div class="stack" style="gap: 2px">
          <span class="small secondary">
            <b>{{ targetCount }}</b> 个任务
            <span class="muted">· {{ featureLabel }}</span>
            <span v-if="selectionParams?.mode === 'selected'" class="muted">
              · 只做 {{ selectionParams.ids.length }} 项
            </span>
          </span>
          <span v-if="blockReason" class="tiny" style="color: var(--danger-ink)">
            <AlertCircle :size="11" style="vertical-align: -1px" /> {{ blockReason }}
          </span>
        </div>
        <div class="row">
          <button class="btn secondary" @click="closeCreate">取消</button>
          <button class="btn primary" :disabled="!!blockReason || submitting" @click="submit">
            <Loader2 v-if="submitting" :size="14" class="spin" />
            {{ submitting ? "创建中…" : "创建任务" }}
          </button>
        </div>
      </div>
    </template>
  </ModalShell>
</template>

<style scoped>
.step {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.step-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
  font-size: var(--fs-md);
}
.step-no {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--surface-sunken);
  color: var(--text);
  font-size: var(--fs-xs);
  font-weight: 700;
}
.feature-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}
.feature-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  padding: 12px;
  border: 1px solid var(--border-strong);
  border-radius: var(--r-md);
  background: var(--surface);
  text-align: left;
  color: var(--text-secondary);
  transition: border-color .15s ease, background-color .15s ease;
}
.feature-card:hover {
  border-color: var(--text);
}
.feature-card.on {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent-ink);
}
.feature-card b {
  font-size: var(--fs-md);
  color: var(--text);
}
.feature-card.on b {
  color: var(--accent-ink);
}
.feature-card small {
  font-size: var(--fs-xs);
  color: var(--text-muted);
  line-height: 1.45;
}
.account-chip {
  cursor: pointer;
  height: 28px;
}
.account-chip.on {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent-ink);
}
.account-chip.off {
  opacity: 0.55;
  cursor: not-allowed;
}
.account-chip .dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}
.course-group {
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  padding: 10px 12px;
  background: var(--surface-muted);
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.course-list,
.catalog-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.course-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 8px;
  border-radius: var(--r-sm);
  cursor: pointer;
}
.course-row:hover {
  background: var(--surface-hover);
}
.course-row.checked {
  background: var(--surface-hover);
}
.course-row.disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.advanced summary {
  list-style: none;
  color: var(--text-secondary);
}
.advanced summary::-webkit-details-marker {
  display: none;
}
@media (max-width: 640px) {
  .feature-grid { grid-template-columns: minmax(0,1fr); }
  .feature-card {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    column-gap: 10px;
  }
  .feature-card small { grid-column: 2; }
  .course-group .row { flex-wrap: wrap; }
  .course-row { flex-wrap: wrap; }
  .course-row .grow { flex-basis: 65%; }
}
</style>
