import assert from "node:assert/strict";
import { test } from "node:test";

import {
  checkedTargetAfterProbe,
  keeneticConfirmText,
  keeneticPushBody,
  routingApplyAllowed,
  routingApplyBlockReason,
} from "./src/routing/applyReady.ts";

const xrayReady = {
  reachable: true,
  configsDirExists: true,
  xkeenInstalled: true,
  activeCore: "xray" as const,
  payload: "xray-json" as const,
};

test("missing catalog, missing XKeen, or another core keeps Apply closed", () => {
  assert.equal(routingApplyAllowed({ ...xrayReady, configsDirExists: false }), false);
  assert.equal(routingApplyAllowed({ ...xrayReady, xkeenInstalled: false }), false);
  assert.equal(routingApplyAllowed({ ...xrayReady, activeCore: "mihomo" }), false);
  assert.equal(routingApplyAllowed({ ...xrayReady, activeCore: "none" }), false);
  assert.equal(
    routingApplyAllowed({
      reachable: true,
      configsDirExists: true,
      xkeenInstalled: false,
      activeCore: "xray",
      payload: "mihomo",
    }),
    false
  );
  assert.equal(routingApplyAllowed(xrayReady), true);
  assert.equal(
    routingApplyAllowed({
      reachable: true,
      configsDirExists: true,
      xkeenInstalled: false,
      activeCore: "mihomo",
      payload: "mihomo",
    }),
    true
  );
  assert.equal(checkedTargetAfterProbe("router", { ...xrayReady, activeCore: "mihomo" }), "");
  assert.equal(checkedTargetAfterProbe("router", xrayReady), "router");
  assert.match(routingApplyBlockReason({ ...xrayReady, configsDirExists: false }), /Каталога/);
  assert.match(routingApplyBlockReason({ ...xrayReady, xkeenInstalled: false }), /XKeen/);
  assert.match(routingApplyBlockReason({ ...xrayReady, activeCore: "mihomo" }), /не Xray/);
});

test("confirmation names the VPS and client and does not carry a subscription", () => {
  const text = keeneticConfirmText({
    sshTarget: "keenetic-home",
    port: 222,
    configsDir: "/opt/etc/xray/configs",
    restartCommand: "xkeen -restart",
    fileNames: ["04_outbounds.json", "05_routing.json"],
    serverName: "Лаборатория",
    clientName: "Домашний",
  });
  assert.match(text.description, /Лаборатория/);
  assert.match(text.description, /Домашний/);
  assert.doesNotMatch(text.description, /https?:|\/sub\/|vless:|subscription/i);
  const body = keeneticPushBody({
    clientId: "client-1",
    serverId: "server-1",
    pushOutbounds: true,
    pushRouting: true,
  });
  assert.deepEqual(Object.keys(body).sort(), [
    "client_id",
    "push_outbounds",
    "push_routing",
    "server_id",
  ]);
});
