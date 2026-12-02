"""BlendGate Thin N-Panel Bridge Addon for Blender 4.2+ / 5.2 LTS / 5.3+.

Engineering Invariant (BlendGate v3.0 §3.1):
- ZERO duplicated validation logic inside Blender!
- Shells out to the host `blendgate` CLI (`--format json,html`), parses its JSON result,
  highlights offending objects AND exact offending faces/edges/vertices in Edit Mode,
  and opens the single-file HTML report.
"""

import json
import shutil
import subprocess
import tempfile
import webbrowser
from pathlib import Path

import bpy  # type: ignore[import-not-found]
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, IntProperty, StringProperty  # type: ignore[import-not-found]
from bpy.types import Operator, Panel, PropertyGroup, UIList  # type: ignore[import-not-found]

bl_info = {
    "name": "BlendGate QA Panel",
    "author": "BlendGate Contributors",
    "version": (0, 3, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar (N) > BlendGate",
    "description": "Studio BlendGate quality gate runner with live finding search, Edit Mode defect selection, safe R2 repair & Workbench launch",
    "category": "Scene",
}


class BG_FindingItem(PropertyGroup):
    severity: StringProperty(name="Severity")
    status: StringProperty(name="Status")
    rule_id: StringProperty(name="Rule ID")
    object_name: StringProperty(name="Object Name")
    object_path: StringProperty(name="Object Path")
    summary: StringProperty(name="Summary")
    element_kind: StringProperty(name="Element Kind", default="")
    element_indices_json: StringProperty(name="Element Indices JSON", default="")
    element_count: IntProperty(name="Element Count", default=0)


class BG_SceneSettings(PropertyGroup):
    cli_executable: StringProperty(
        name="BlendGate CLI",
        description="Path to `blendgate` executable (leave as `blendgate` to use PATH)",
        default="blendgate",
    )
    profile_mode: EnumProperty(
        name="Profile",
        items=[
            ("unreal-static-prop", "Unreal Static Prop", "Built-in Unreal Engine static prop profile"),
            ("unreal-nanite-asset", "Unreal 5.5+ Nanite Mesh", "Built-in UE 5.5+ Nanite high-density asset profile"),
            ("unreal-skeletal-mesh", "Unreal Skeletal Mesh", "Built-in Unreal Engine skeletal mesh & rigging profile"),
            ("ai-3d-intake", "AI 3D Intake (Meshy/Tripo/Hunyuan3D)", "Built-in AI-generated 3D asset QA gate"),
            ("web-mobile-glb", "WebGPU / Mobile GLB", "Built-in WebGPU, <model-viewer> & Mobile GLB delivery profile"),
            ("spatial-visionos", "Spatial (Apple visionOS / USDZ)", "Built-in Apple visionOS & RealityKit USDZ profile"),
            ("unity-static-prop", "Unity Static Prop", "Built-in Unity static prop profile"),
            ("godot-static-prop", "Godot 4 Static Prop", "Built-in Godot 4 static prop profile"),
            ("generic-static-prop", "Generic Static Prop", "Built-in engine-agnostic profile"),
            ("CUSTOM", "Custom YAML...", "Select a project YAML policy file"),
        ],
        default="unreal-static-prop",
    )
    custom_profile_path: StringProperty(
        name="YAML Path",
        subtype="FILE_PATH",
        default="",
    )
    rules_dir: StringProperty(
        name="Custom Rules Dir",
        description="Optional directory of studio Python rule plugins (--rules-dir)",
        subtype="DIR_PATH",
        default="",
    )
    render_thumbs: BoolProperty(
        name="Render Evidence Thumbnails",
        description="Pass --render-thumbs to embed thumbnails in the HTML report on errors",
        default=False,
    )
    last_status: StringProperty(name="Last Status", default="Not run yet")
    last_summary: StringProperty(name="Last Summary", default="")
    last_repair_summary: StringProperty(name="Last Repair Plan", default="")
    last_repair_count: IntProperty(name="R2 Fixable Count", default=0)
    last_html_report: StringProperty(name="Last HTML Report", default="")
    findings_search: StringProperty(
        name="Search",
        description="Filter findings by rule ID, object name, or summary text",
        default="",
    )
    findings_severity_filter: EnumProperty(
        name="Severity",
        items=[
            ("ALL", "All", "Show all findings"),
            ("ERROR", "Error", "Show blocking errors only"),
            ("WARNING", "Warning", "Show warnings only"),
            ("WAIVED", "Waived", "Show waived findings only"),
        ],
        default="ALL",
    )
    findings: CollectionProperty(type=BG_FindingItem)
    active_finding_index: IntProperty(name="Active Finding", default=0)


class BG_UL_FindingsList(UIList):
    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        props = context.scene.blendgate_settings
        query = (props.findings_search or "").strip().lower()
        sev_flt = props.findings_severity_filter

        flt_flags = []
        for item in items:
            show = True
            if sev_flt == "WAIVED":
                show = item.status == "waived"
            elif sev_flt == "ERROR":
                show = item.status == "fail" and item.severity == "error"
            elif sev_flt == "WARNING":
                show = item.status == "fail" and item.severity == "warning"
            if show and query:
                hay = f"{item.rule_id} {item.object_name} {item.summary}".lower()
                show = query in hay
            flt_flags.append(self.bitflag_filter_item if show else 0)
        return flt_flags, []

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        ico = "ERROR" if item.severity == "error" else ("INFO" if item.status in {"not_checked", "waived"} else "FUND")
        tag = "WAIVED" if item.status == "waived" else item.severity.upper()
        row = layout.row(align=True)
        row.label(text=f"[{tag}] {item.rule_id}", icon=ico)
        row.label(text=item.object_name or "Scene")


class BG_OT_RunCheck(Operator):
    bl_idname = "blendgate.run_check"
    bl_label = "Run BlendGate Check"
    bl_description = "Invoke local BlendGate CLI on the saved .blend file (strictly read-only)"

    def execute(self, context):
        props = context.scene.blendgate_settings
        blend_fp = bpy.data.filepath
        if not blend_fp:
            self.report({"ERROR"}, "Please save the .blend file before running BlendGate.")
            return {"CANCELLED"}
        if bpy.data.is_dirty:
            self.report({"WARNING"}, "Unsaved changes detected; BlendGate inspects the last saved file on disk.")

        cli_bin = shutil.which(props.cli_executable) or props.cli_executable
        profile_arg = (
            bpy.path.abspath(props.custom_profile_path)
            if props.profile_mode == "CUSTOM"
            else props.profile_mode
        )
        if props.profile_mode == "CUSTOM" and not Path(profile_arg).is_file():
            self.report({"ERROR"}, f"Custom profile YAML not found: {profile_arg}")
            return {"CANCELLED"}

        out_dir = Path(tempfile.gettempdir()) / "blendgate_addon_reports"
        out_dir.mkdir(parents=True, exist_ok=True)
        blend_path = Path(blend_fp).resolve()

        cmd = [
            cli_bin,
            "scan",
            str(blend_path),
            "--profile",
            profile_arg,
            "--format",
            "json,html",
            "--out",
            str(out_dir),
            "--blender",
            bpy.app.binary_path,
        ]
        if props.render_thumbs:
            cmd.append("--render-thumbs")
        if props.rules_dir:
            rd = Path(bpy.path.abspath(props.rules_dir)).resolve()
            if rd.is_dir():
                cmd.extend(["--rules-dir", str(rd)])

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                check=False,
            )
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, f"Failed to execute BlendGate CLI ({cli_bin}): {exc}")
            return {"CANCELLED"}

        json_report = out_dir / f"{blend_path.stem}.blendgate.json"
        html_report = out_dir / f"{blend_path.stem}.blendgate.html"
        if not json_report.is_file():
            self.report({"ERROR"}, f"BlendGate produced no JSON report (exit={proc.returncode}): {proc.stderr[:240]}")
            return {"CANCELLED"}

        data = json.loads(json_report.read_text(encoding="utf-8"))
        s = data.get("summary", {})
        props.last_status = str(data.get("status", "unknown")).upper()
        score = s.get("quality_score")
        grade = s.get("quality_grade", "")
        score_txt = f"Score: {float(score):.0f} ({grade}) | " if score is not None else ""
        props.last_summary = (
            f"{score_txt}Errors: {s.get('errors', 0)} | Warnings: {s.get('warnings', 0)} | "
            f"Waived: {s.get('waived', 0)}"
        )
        props.last_html_report = str(html_report) if html_report.is_file() else ""

        props.findings.clear()
        props.active_finding_index = 0
        for f in data.get("findings", []):
            item = props.findings.add()
            item.severity = str(f.get("severity", "info"))
            item.status = str(f.get("status", "fail"))
            item.rule_id = str(f.get("rule_id", ""))
            item.object_path = str(f.get("object_path", "Scene"))
            item.object_name = item.object_path.split("/")[-1]
            item.summary = str(f.get("summary", ""))
            item.element_kind = ""
            item.element_indices_json = ""
            item.element_count = 0
            for ev in f.get("evidence", []) or []:
                if isinstance(ev, dict) and ev.get("type") == "mesh_elements":
                    vals = ev.get("value") or []
                    if isinstance(vals, list) and vals:
                        item.element_kind = str(ev.get("key", ""))
                        item.element_indices_json = json.dumps(vals)
                        item.element_count = len(vals)
                        break

        self.report({"INFO" if props.last_status == "PASS" else "WARNING"}, f"BlendGate {props.last_status}: {props.last_summary}")
        return {"FINISHED"}


class BG_OT_SelectFindingObject(Operator):
    bl_idname = "blendgate.select_finding_object"
    bl_label = "Highlight Object"
    bl_description = "Select the object referenced by the active finding in the 3D Viewport"

    def execute(self, context):
        props = context.scene.blendgate_settings
        if not props.findings or props.active_finding_index < 0 or props.active_finding_index >= len(props.findings):
            return {"CANCELLED"}
        item = props.findings[props.active_finding_index]
        obj = bpy.data.objects.get(item.object_name)
        if obj is None:
            self.report({"INFO"}, f"No scene object named '{item.object_name}'.")
            return {"CANCELLED"}
        if obj.name not in context.view_layer.objects or obj.hide_viewport:
            self.report({"WARNING"}, f"Object '{item.object_name}' is hidden or not in the active View Layer.")
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.ops.object.select_all(action="DESELECT")
        try:
            obj.select_set(True)
        except RuntimeError as exc:
            self.report({"WARNING"}, f"Cannot select '{item.object_name}': {exc}")
            return {"CANCELLED"}
        context.view_layer.objects.active = obj
        return {"FINISHED"}


class BG_OT_SelectFindingElements(Operator):
    bl_idname = "blendgate.select_finding_elements"
    bl_label = "Select Defect Elements"
    bl_description = "Enter Edit Mode and directly select the exact offending faces, edges, or vertices"

    def execute(self, context):
        props = context.scene.blendgate_settings
        if not props.findings or props.active_finding_index < 0 or props.active_finding_index >= len(props.findings):
            return {"CANCELLED"}
        item = props.findings[props.active_finding_index]
        if not item.element_kind or not item.element_indices_json:
            self.report({"INFO"}, "Active finding does not include element-level mesh indices.")
            return {"CANCELLED"}

        obj = bpy.data.objects.get(item.object_name)
        if obj is None or obj.type != "MESH":
            self.report({"WARNING"}, f"Mesh object '{item.object_name}' not found in scene.")
            return {"CANCELLED"}
        if obj.name not in context.view_layer.objects or obj.hide_viewport:
            self.report({"WARNING"}, f"Mesh object '{item.object_name}' is hidden or not in the active View Layer.")
            return {"CANCELLED"}

        indices = {int(i) for i in json.loads(item.element_indices_json)}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        context.view_layer.objects.active = obj

        mesh = obj.data
        for p in mesh.polygons:
            p.select = False
        for e in mesh.edges:
            e.select = False
        for v in mesh.vertices:
            v.select = False

        selected_count = 0
        if item.element_kind == "face_indices":
            for idx in indices:
                if 0 <= idx < len(mesh.polygons):
                    mesh.polygons[idx].select = True
                    selected_count += 1
            context.tool_settings.mesh_select_mode = (False, False, True)
        elif item.element_kind == "edge_indices":
            for idx in indices:
                if 0 <= idx < len(mesh.edges):
                    mesh.edges[idx].select = True
                    selected_count += 1
            context.tool_settings.mesh_select_mode = (False, True, False)
        elif item.element_kind == "vertex_indices":
            for idx in indices:
                if 0 <= idx < len(mesh.vertices):
                    mesh.vertices[idx].select = True
                    selected_count += 1
            context.tool_settings.mesh_select_mode = (True, False, False)

        bpy.ops.object.mode_set(mode="EDIT")
        self.report({"INFO"}, f"Selected {selected_count} offending element(s) on '{obj.name}'.")
        return {"FINISHED"}


class BG_OT_OpenHtmlReport(Operator):
    bl_idname = "blendgate.open_html_report"
    bl_label = "Open HTML Report"
    bl_description = "Open the generated single-file HTML acceptance report in your web browser"

    def execute(self, context):
        fp = context.scene.blendgate_settings.last_html_report
        if not fp or not Path(fp).is_file():
            self.report({"ERROR"}, "No HTML report available yet. Run BlendGate Check first.")
            return {"CANCELLED"}
        webbrowser.open(Path(fp).as_uri())
        return {"FINISHED"}


class BG_OT_PreviewRepairPlan(Operator):
    bl_idname = "blendgate.preview_repair_plan"
    bl_label = "Preview Safe R2 Plan"
    bl_description = "Run `blendgate repair plan` (read-only dry-run) to list safe R2 auto-repairs"

    def execute(self, context):
        props = context.scene.blendgate_settings
        blend_fp = bpy.data.filepath
        if not blend_fp:
            self.report({"ERROR"}, "Please save the .blend file before running Repair Plan.")
            return {"CANCELLED"}
        cli_bin = shutil.which(props.cli_executable) or props.cli_executable
        profile_arg = bpy.path.abspath(props.custom_profile_path) if props.profile_mode == "CUSTOM" else props.profile_mode
        if props.profile_mode == "CUSTOM" and not Path(profile_arg).is_file():
            self.report({"ERROR"}, f"Custom profile YAML not found: {profile_arg}")
            return {"CANCELLED"}
        cmd = [cli_bin, "repair", "plan", str(Path(blend_fp).resolve()), "--profile", profile_arg, "--blender", bpy.app.binary_path]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                check=False,
            )
            plan = json.loads(proc.stdout)
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, f"Failed to build repair plan: {exc}")
            return {"CANCELLED"}

        if plan.get("error"):
            props.last_repair_count = 0
            props.last_repair_summary = f"Repair plan error: {plan['error']}"
            self.report({"ERROR"}, props.last_repair_summary)
            return {"CANCELLED"}

        r2_cnt = int(plan.get("auto_fixable_count", 0))
        r3_cnt = int(plan.get("manual_count", 0))
        props.last_repair_count = r2_cnt
        props.last_repair_summary = f"R2 Auto-Fixable: {r2_cnt} | R3 Manual: {r3_cnt}"
        self.report({"INFO"}, props.last_repair_summary)
        return {"FINISHED"}


class BG_OT_ApplySafeRepair(Operator):
    bl_idname = "blendgate.apply_safe_repair"
    bl_label = "Apply Safe R2 Repairs"
    bl_description = "Create a mandatory backup, apply approved R2 auto-repairs via BlendGate CLI, and reload file"

    def invoke(self, context, event):
        if bpy.data.is_dirty:
            self.report({"ERROR"}, "Save your .blend changes first so Apply Safe Repair will not overwrite unsaved edits.")
            return {"CANCELLED"}
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        props = context.scene.blendgate_settings
        blend_fp = bpy.data.filepath
        if not blend_fp:
            self.report({"ERROR"}, "Please save the .blend file before applying repairs.")
            return {"CANCELLED"}
        if bpy.data.is_dirty:
            self.report({"ERROR"}, "Unsaved edits detected. Save the .blend file before applying R2 repairs.")
            return {"CANCELLED"}
        cli_bin = shutil.which(props.cli_executable) or props.cli_executable
        profile_arg = bpy.path.abspath(props.custom_profile_path) if props.profile_mode == "CUSTOM" else props.profile_mode
        if props.profile_mode == "CUSTOM" and not Path(profile_arg).is_file():
            self.report({"ERROR"}, f"Custom profile YAML not found: {profile_arg}")
            return {"CANCELLED"}
        cmd = [cli_bin, "repair", "apply", str(Path(blend_fp).resolve()), "--profile", profile_arg, "--yes", "--blender", bpy.app.binary_path]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                check=False,
            )
            res = json.loads(proc.stdout)
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, f"Repair apply failed: {exc}")
            return {"CANCELLED"}

        if res.get("status") == "error" or res.get("error"):
            err_msg = str(res.get("error") or "Repair apply failed.")
            props.last_repair_summary = f"Repair failed: {err_msg}"
            self.report({"ERROR"}, err_msg)
            return {"CANCELLED"}

        applied = len(res.get("applied") or [])
        backup = res.get("backup_path", "")
        saved = bool(res.get("saved", False))
        props.last_repair_count = 0
        if saved:
            props.last_repair_summary = f"Applied {applied} R2 fix(es); backup saved."
            bpy.ops.wm.revert_mainfile()
            self.report({"INFO"}, f"Applied {applied} R2 repair(s). Backup: {backup}")
        else:
            skipped_cnt = len(res.get("skipped") or [])
            props.last_repair_summary = f"No changes saved ({applied} applied, {skipped_cnt} skipped)."
            self.report({"WARNING"}, props.last_repair_summary)
        return {"FINISHED"}


class BG_OT_OpenWorkbench(Operator):
    bl_idname = "blendgate.open_workbench"
    bl_label = "Open Studio Workbench"
    bl_description = "Launch the local BlendGate Studio Workbench web UI in your browser"

    def execute(self, context):
        props = context.scene.blendgate_settings
        cli_bin = shutil.which(props.cli_executable) or props.cli_executable
        try:
            subprocess.Popen([cli_bin, "ui", "--port", "8765"])
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, f"Failed to launch BlendGate UI: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, "Launched BlendGate Studio Workbench on http://127.0.0.1:8765/")
        return {"FINISHED"}


class BG_PT_MainPanel(Panel):
    bl_label = "BlendGate QA Gate"
    bl_idname = "BG_PT_main_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "BlendGate"

    def draw(self, context):
        layout = self.layout
        props = context.scene.blendgate_settings

        layout.prop(props, "profile_mode")
        if props.profile_mode == "CUSTOM":
            layout.prop(props, "custom_profile_path")
        layout.prop(props, "rules_dir")
        layout.prop(props, "render_thumbs")
        layout.prop(props, "cli_executable")

        row = layout.row(align=True)
        row.scale_y = 1.3
        row.operator("blendgate.run_check", icon="CHECKMARK")
        row.operator("blendgate.open_workbench", text="", icon="WORLD")

        box = layout.box()
        box.label(text=f"Status: {props.last_status}")
        if props.last_summary:
            box.label(text=props.last_summary)
        rep_row = box.row(align=True)
        rep_row.operator("blendgate.preview_repair_plan", icon="TOOL_SETTINGS")
        if props.last_repair_count > 0:
            rep_row.operator("blendgate.apply_safe_repair", icon="MODIFIER_ON")
        if props.last_repair_summary:
            box.label(text=props.last_repair_summary)
        if props.last_html_report:
            box.operator("blendgate.open_html_report", icon="URL")

        if props.findings:
            layout.label(text=f"Findings ({len(props.findings)}):")
            flt_row = layout.row(align=True)
            flt_row.prop(props, "findings_search", text="", icon="VIEWZOOM")
            flt_row.prop(props, "findings_severity_filter", text="")
            layout.template_list("BG_UL_FindingsList", "", props, "findings", props, "active_finding_index", rows=5)
            idx = props.active_finding_index
            if 0 <= idx < len(props.findings):
                active = props.findings[idx]
                detail = layout.box()
                detail.label(text=active.summary)
                btn_row = detail.row(align=True)
                btn_row.operator("blendgate.select_finding_object", icon="RESTRICT_SELECT_OFF")
                if active.element_count > 0:
                    btn_row.operator(
                        "blendgate.select_finding_elements",
                        text=f"Select Defect ({active.element_count})",
                        icon="EDITMODE_HLT",
                    )


_CLASSES = (
    BG_FindingItem,
    BG_SceneSettings,
    BG_UL_FindingsList,
    BG_OT_RunCheck,
    BG_OT_SelectFindingObject,
    BG_OT_SelectFindingElements,
    BG_OT_OpenHtmlReport,
    BG_OT_PreviewRepairPlan,
    BG_OT_ApplySafeRepair,
    BG_OT_OpenWorkbench,
    BG_PT_MainPanel,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.blendgate_settings = bpy.props.PointerProperty(type=BG_SceneSettings)


def unregister():
    del bpy.types.Scene.blendgate_settings
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
