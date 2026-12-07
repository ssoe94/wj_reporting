import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";
import type { FieldMaterialsResponse, FieldMaterialSchedulePlan } from "../src/domains/field/api.ts";

const compile = (path: string) => ts.transpileModule(readFileSync(new URL(path, import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
}).outputText;

async function schedule(plans: Record<string, unknown>[]) {
  const api: Record<string, any> = {};
  new Function("require", "exports", compile("../src/domains/field/api.ts"))((name: string) => {
    assert.equal(name, "@/shared/api/http");
    return { http: { get: async (path: string) => {
      assert.equal(path, "/production/field-materials/?date=2026-12-08");
      return { data: { machine_schedules: [{ machine_number: 1, plans }] } };
    } } };
  }, api);
  const data: FieldMaterialsResponse = await api.getFieldMaterials("2026-12-08");
  return data.machine_schedules![0].plans;
}

test("field plan normalization preserves zero source sequences without inventing zero for absent sequences", async () => {
  const plans = await schedule([
    { source_sequence: 0, display_order: 1 },
    { sequence: 0, source_sequence: 0, display_order: 2 },
    { sequence: null, source_sequence: 0, display_order: 3 },
    { sequence: 1, source_sequence: 1, display_order: 4 },
    { display_order: 5 },
  ]);
  assert.deepEqual(plans.map(row => row.sequence), [0, 0, 0, 1, 5]);
  assert.deepEqual(plans.map(row => row.source_sequence), [0, 0, 0, 1, null]);
});

test("field material cards display source sequence zero independently of the one-based display order", async () => {
  const page: Record<string, any> = {};
  const jsx = (type: unknown, props: unknown) => ({ type, props });
  new Function("require", "exports", compile("../src/pages/development/FieldMaterialsPage.tsx")
    + "\nexports.SchedulePlanCard = SchedulePlanCard;")((name: string) => {
    if (name === "react/jsx-runtime") return { jsx, jsxs: jsx };
    return {};
  }, page);
  const text = (node: any): string => Array.isArray(node) ? node.map(text).join("")
    : node?.props ? text(node.props.children) : typeof node === "string" || typeof node === "number" ? String(node) : "";
  const [zero, missing] = await schedule([{ source_sequence: 0, display_order: 1 }, { display_order: 2 }]);
  const render = (plan: FieldMaterialSchedulePlan, language: "ko" | "zh") => text(page.SchedulePlanCard({
    plan, language, canEdit: false, repairingDocumentId: null,
  }));
  for (const language of ["ko", "zh"] as const) {
    assert.match(render(zero, language), /1 · Seq 0/);
    assert.doesNotMatch(render(missing, language), /Seq/);
  }
});
