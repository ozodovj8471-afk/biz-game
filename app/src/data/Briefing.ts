// Owner's daily briefing — the actionable "what to pay attention to today" list.
// Задачи строятся в Dashboard.ts из данных (реальных из real.json или демо).

export type Priority = 'high' | 'med' | 'low';

export interface OwnerTask {
  id: string;
  priority: Priority;
  icon: string;
  title: string;
  detail: string;
  action: string; // suggested next step for the owner
  managerIndex?: number; // индекс сотрудника в model.staff.list → подсветить его стол в офисе
  agent?: string; // какой ИИ-агент взял задачу в работу
  source?: string; // «1С» когда задача из реальных данных, «демо» — из демо-набора
  done?: boolean;
}
