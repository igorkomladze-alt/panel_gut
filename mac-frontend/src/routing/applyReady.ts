export type RouterCore = "xray" | "mihomo" | "none";
export type RouterPayload = "xray-json" | "mihomo";

export interface RoutingTargetCheck {
  reachable: boolean;
  configsDirExists: boolean;
  xkeenInstalled: boolean;
  activeCore: RouterCore;
  payload: RouterPayload;
}

export function routingApplyAllowed(check: RoutingTargetCheck): boolean {
  if (!check.reachable || !check.configsDirExists) return false;
  if (check.payload === "xray-json") {
    return check.xkeenInstalled && check.activeCore === "xray";
  }
  return check.activeCore === "mihomo";
}

export function routingApplyBlockReason(check: RoutingTargetCheck): string {
  if (!check.reachable) return "Роутер недоступен. «Применить» закрыто.";
  if (!check.configsDirExists) return "Каталога конфигов нет. «Применить» закрыто.";
  if (check.payload === "xray-json" && !check.xkeenInstalled) {
    return "XKeen не найден. «Применить» закрыто.";
  }
  if (check.payload === "xray-json" && check.activeCore !== "xray") {
    return "Ядро роутера не Xray. JSON для Xray не применяется.";
  }
  if (check.payload === "mihomo" && check.activeCore !== "mihomo") {
    return "Ядро роутера не Mihomo. Конфиг Mihomo не применяется.";
  }
  return "";
}

export function checkedTargetAfterProbe(targetKey: string, check: RoutingTargetCheck): string {
  return routingApplyAllowed(check) ? targetKey : "";
}

export function keeneticPushBody(input: {
  clientId: string;
  serverId: string | null;
  pushOutbounds: boolean;
  pushRouting: boolean;
}): {
  client_id: string | null;
  server_id: string | null;
  push_outbounds: boolean;
  push_routing: boolean;
} {
  return {
    client_id: input.clientId || null,
    server_id: input.serverId,
    push_outbounds: input.pushOutbounds,
    push_routing: input.pushRouting,
  };
}

export function keeneticConfirmText(input: {
  sshTarget: string;
  port: number;
  configsDir: string;
  restartCommand: string;
  fileNames: string[];
  serverName: string | null;
  clientName: string | null;
}): { title: string; description: string } {
  const files = input.fileNames.filter(Boolean).join(" и ");
  const restart =
    input.restartCommand !== "none"
      ? `, после чего выполнится перезапуск (${input.restartCommand}).`
      : ".";
  const server = input.serverName?.trim() || "не выбран";
  const client = input.clientName?.trim() || "не выбран";
  return {
    title: `Отправить конфиги XKeen на ${input.sshTarget}:${input.port}?`,
    description: `VPS «${server}», клиент «${client}». Будут записаны ${files} в ${input.configsDir}${restart}`,
  };
}
