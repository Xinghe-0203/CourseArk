import { active, features } from "./format";
import type { AccountWorkspace, Course, Task } from "./types";

export function courseKey(accountId: string, course: Pick<Course, "course_id" | "class_id">) {
  return [accountId, course.course_id, course.class_id].join(":");
}

/** 当前任务与最近的完整结果各建一次索引，较早的结果用服务端的班级摘要补齐。 */
export function courseRows(workspace: AccountWorkspace) {
  const keyFor = (course: Pick<Course, "course_id" | "class_id">, feature: string) =>
    courseKey(workspace.account.id, course) + ":" + feature;
  function group(tasks: Task[]) {
    const index = new Map<string, Task[]>();
    for (const task of tasks) {
      const key = keyFor(task, task.feature);
      if (!index.has(key)) index.set(key, []);
      index.get(key)!.push(task);
    }
    return index;
  }
  const grouped = group(workspace.tasks);
  const recent = group(workspace.recent);
  return workspace.courses.map((course) => {
    let hidden = 0;
    const entries = Object.keys(features).map((key) => {
      const id = keyFor(course, key);
      const current = grouped.get(id) || [];
      const previous = recent.get(id) || [];
      const summary = course.task_history?.[key];
      const history = summary ? previous.find((task) => task.id === summary.id) : previous[0];
      const task = current.find(active) || current[0] || history;
      const count = current.length + (summary?.count ?? previous.length);
      hidden += Math.max(0, count - 1);
      return {
        key,
        id: task?.id || summary?.id,
        status: task?.status || summary?.status,
        percent: task?.progress?.percent,
      };
    });
    return { course, entries, hidden };
  });
}
