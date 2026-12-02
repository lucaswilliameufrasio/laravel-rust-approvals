export const statuses = {
  pending: 'Pendente',
  approved: 'Aprovada',
  rejected: 'Rejeitada',
  expired: 'Expirada',
};

export const labels: Record<string, string> = {
  checkout: 'Checkout',
  catalogo: 'Catálogo',
  notificacoes: 'Notificações',
  homologacao: 'Homologação',
  producao: 'Produção',
};

export type Status = keyof typeof statuses;

export interface Approval {
  id: number;
  service: string;
  version: string;
  environment: string;
  justification: string;
  status: Status;
  requester_id: number;
  approver_id: number;
  requested_at: number;
  deadline: number;
}

export interface ApprovalEvent {
  id: number;
  actor_id: number | null;
  kind: Status | 'created';
  occurred_at: number;
  reason: string | null;
}

const utc = new Intl.DateTimeFormat('pt-BR', {
  dateStyle: 'short',
  timeStyle: 'short',
  timeZone: 'UTC',
});

export function dateTime(seconds: number) {
  return `${utc.format(seconds * 1000)} UTC`;
}
