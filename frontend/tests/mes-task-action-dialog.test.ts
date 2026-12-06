import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

type Element = { type: unknown; props: Record<string, any> };
const nodes = (value: any): Element[] => Array.isArray(value) ? value.flatMap(nodes)
  : value?.props ? [value, ...nodes(value.props.children)] : [];
const text = (value: any): string => Array.isArray(value) ? value.map(text).join("")
  : value?.props ? text(value.props.children) : typeof value === "string" || typeof value === "number" ? String(value) : "";

test("task dialog renders localized MES permission denial without provider text or a resend action", () => {
  const compiled = ts.transpileModule(readFileSync(new URL("../src/domains/production/components/MesTaskActionDialog.tsx", import.meta.url), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const labels = [...readFileSync(new URL("../src/i18n.tsx", import.meta.url), "utf8")
    .matchAll(/'machineBoard\.action\.why\.permission_required': '([^']+)'/g)].map(match => match[1]);
  assert.deepEqual(labels, ["MES 권한 필요", "需开通 MES 权限"]);
  for (const kind of ["reason", "warning"]) {
    const boardLabels = [...readFileSync(new URL("../src/i18n.tsx", import.meta.url), "utf8")
      .matchAll(new RegExp(`'mesTasks\\.${kind}\\.permission_required': '([^']+)'`, "g"))].map(match => match[1]);
    assert.deepEqual(boardLabels, labels, "board reason and warning surfaces use the same verified permission label");
  }
  for (const label of labels) for (const action of ["start", "close_work_order"]) for (const reason of ["permission_required", "mes_rejected"]) {
    let posts = 0;
    const item = { action, task_id: "task-1", task_code: "SYNTHETIC-TASK", work_order_code: "SYNTHETIC-WO",
      part_no: "SYNTHETIC-PART", machine_number: 1, expected_status: 1 };
    const response = { request_id: "SYNTHETIC", results: [{ ...item, outcome: "rejected", reason, mes_code: 3500060,
      mes_message: "SYNTHETIC raw provider message URL_NO_PERMISSION" }] };
    const modules: Record<string, unknown> = {
      react: { useState: (value: any) => [typeof value === "function" ? value() : value, () => {}],
        useRef: (value: any) => ({ current: value }), useEffect: () => {}, useId: () => "synthetic-dialog" },
      "react/jsx-runtime": { jsx: (type: unknown, props: any) => ({ type, props }), jsxs: (type: unknown, props: any) => ({ type, props }) },
      "react-dom": { createPortal: (element: unknown) => element },
      "@tanstack/react-query": { useMutation: () => ({ data: response, isPending: false }) },
      "@/i18n": { useLang: () => ({ t: (key: string) => key === "machineBoard.action.why.permission_required" ? label : key }) },
      "@/domains/auth/auth-storage": { getAuthSessionSnapshot: () => ({ id: "SYNTHETIC-OWNER" }) },
      "@/domains/production/mes-task-actions-api": { postMesTaskActions: () => { posts++; }, mesTaskActionFence: () => "task-1:start" },
    };
    const exports: Record<string, any> = {};
    new Function("require", "exports", "document", compiled)((key: string) => { assert.ok(key in modules, key); return modules[key]; }, exports, { body: {} });
    const tree = exports.MesTaskActionDialog({ title: "SYNTHETIC", items: [item], attempts: new Set(), onClose: () => {} });
    assert.match(text(tree), new RegExp(label)); assert.doesNotMatch(text(tree), /raw provider|URL_NO_PERMISSION|3500060/);
    assert.equal(nodes(tree).filter(node => node.type === "button").length, 1, "result offers only close, no execution retry");
    assert.equal(posts, 0);
  }
});
