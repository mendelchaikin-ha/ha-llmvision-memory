# LLM Vision Memory Manager

A small Home Assistant integration that saves people straight into
[LLM Vision](https://github.com/valentinfrlch/ha-llmvision)'s memory, so you never
copy a file path into the LLM Vision settings form again.

## Why

LLM Vision can recognize people from reference photos ("memory"), but the only way
to add one is to type an image path and a description into its settings form.
Snapshots used by notification automations are usually overwritten slots, so a
path pasted later often points at the wrong photo.

This integration adds actions that copy the photo to a private folder
(`/config/llmvision_memory/`) and write it into LLM Vision's memory directly.
LLM Vision reads memory on every request, so it is used on the next analysis.

## Actions

| Action | What it does |
|---|---|
| `llmvision_memory.remember` | Save a photo of a person. Give `name` and either `image_path` or `camera_entity`. Optional `description` (default `This is <name>`) and `max_per_person` (default 3; older photos are removed). |
| `llmvision_memory.forget` | Remove every memory photo for `name`. |
| `llmvision_memory.list` | Return what is in memory (response only). |

Also adds `sensor.llmvision_memory_memory_images`: total photos, with a per-person
count in the `people` attribute.

It also stores the photos pre-shrunk (512 px, the size LLM Vision uses), and
re-syncs if you edit memory in LLM Vision's own form, so LLM Vision never
re-encodes them on every request or keeps a stale photo after a path is swapped.

## Example: "Remember as…" notification button

```yaml
triggers:
  - trigger: event
    event_type: mobile_app_notification_action
    event_data:
      action: REMEMBER_PERSON
actions:
  - action: llmvision_memory.remember
    data:
      name: "{{ trigger.event.data.reply_text | trim }}"
      image_path: /config/www/snapshots/porch_event_1.jpg
    response_variable: saved
  - action: notify.mobile_app_phone
    data:
      title: "Remembered {{ saved.name }}"
      message: "{{ saved.images_for_person }} photo(s) of {{ saved.name }} in memory."
```

Then use `use_memory: true` on any LLM Vision analyzer call.

## Install

HACS → ⋮ → Custom repositories → add this repo as an **Integration** → install →
restart → Settings → Devices & services → Add integration → **LLM Vision Memory Manager**.

Requires LLM Vision 1.7.x with its Settings entry set up.

## Tips

- 2–3 clear photos per person from different angles beat many poor ones.
  Close-up shots (doorbell, front door) work better than wide yard shots.
- Every memory photo is sent with each `use_memory` request, so keep the set small.
