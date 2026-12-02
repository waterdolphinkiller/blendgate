# Outsourcing Delivery Acceptance Guide (外包交付整包验收指南)

This guide covers using BlendGate to audit an entire vendor asset drop (`.blend`, `.glb`, `.gltf`, `.fbx`) and produce a single-file HTML acceptance report ready to share via Slack, WeChat, Feishu, or email.

## 1. Create a Studio Policy (Single-Level Inheritance)

Create `studio-prop.yaml` inheriting from BlendGate's built-in `unreal-static-prop` profile:

```yaml
schema_version: 1
extends: unreal-static-prop

profile:
  id: studio-unreal-prop
  name: Studio Static Prop Standard

rules:
  geometry.triangle_budget:
    max_triangles: 10000
  texture.max_dimension:
    max_dimension: 2048
    severity: error
```

Verify effective rules:
```bash
blendgate profile validate ./studio-prop.yaml
blendgate profile explain ./studio-prop.yaml
```

## 2. Run Incremental Batch Audit with Visual Evidence Thumbnails

```bash
blendgate batch ./VendorDrop_Week12/ \
  --profile ./studio-prop.yaml \
  --report-dir ./VendorDrop_Report \
  --incremental \
  --render-thumbs \
  --workers 4
```

- Unchanged files reuse `.blendgate-cache/` automatically (keyed by SHA-256, mtime, policy hash, and Blender version).
- Corrupt or crashing `.blend` files produce structured error entries without aborting the batch.
- Send `./VendorDrop_Report/blendgate-report.html` directly to the vendor—zero external links or server required.
- Use the **Copy Markdown Revision Checklist** button inside the HTML report to paste filtered revision items directly into chat or Jira.
