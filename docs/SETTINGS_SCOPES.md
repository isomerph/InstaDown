# Where each setting takes effect

Every saved setting acts in one of three places. This file is made by `python tools/make_settings_scopes.py` from
`src/core/settings_scope.py` and the Settings pages; a test keeps it current.

- **Per download**: copied into each download when you add it. Downloads already in the queue keep what they had.
- **Whole queue**: acts on the queue as a whole, straight away, including downloads that are waiting or running.
- **Whole app**: how the application looks and behaves. No download carries a copy.

## Downloads

| Setting | Acts on |
|---|---|
| `auto_clean_stale_partials` | Per download |
| `auto_clean_stale_days` | Per download |
| `folder` | Per download |
| `media_type` | Per download |
| `preferred_quality` | Per download |
| `container` | Per download |
| `audio_format` | Per download |
| `mp3_quality` | Per download |
| `download_subs` | Per download |
| `include_auto_captions` | Per download |
| `download_thumb` | Per download |
| `download_scope` | Per download |
| `destination_rules` | Per download |
| `audio_language` | Per download |
| `embed_subs` | Per download |
| `embed_thumb_in_file` | Per download |
| `embed_metadata` | Per download |
| `embed_chapters` | Per download |
| `split_chapters` | Per download |
| `sponsorblock` | Per download |
| `sponsorblock_cats` | Per download |
| `sub_format` | Per download |
| `sub_lang` | Per download |
| `subtitle_delivery_mode` | Per download |
| `thumbnail_format` | Per download |
| `write_description` | Per download |
| `write_infojson` | Per download |
| `save_comments` | Per download |
| `filename_format` | Per download |
| `custom_filename_template` | Per download |
| `folder_structure` | Per download |
| `avoid_overwrite` | Per download |
| `duplicate_action` | Per download |
| `download_archive_enabled` | Per download |
| `resume_partial_downloads` | Per download |
| `max_size_mb` | Per download |
| `min_free_space_mb` | Whole queue |
| `categorize_enabled` | Per download |
| `force_mkv_merge` | Per download |
| `advanced_formats` | Per download |
| `clip_enabled` | Per download |
| `max_concurrent_downloads` | Whole queue |
| `max_concurrent_per_domain` | Whole queue |
| `concurrent_fragment_downloads` | Per download |
| `aria2c_enabled` | Per download |
| `aria2c_connections` | Per download |
| `speed_limit` | Whole queue |
| `custom_speed` | Whole queue |
| `private_mode` | Per download |

## Network

| Setting | Acts on |
|---|---|
| `proxy` | Per download |
| `proxy_policy` | Per download |
| `proxy_rules` | Per download |
| `source_address` | Per download |
| `force_ip_mode` | Per download |
| `user_agent` | Per download |
| `referer` | Per download |
| `custom_headers` | Per download |
| `max_retries` | Per download |
| `retry_delay_seconds` | Per download |
| `retry_delay_schedule` | Per download |
| `retry_exponential` | Per download |
| `retry_network` | Per download |
| `retry_http` | Per download |
| `retry_timeout` | Per download |
| `retry_fragments` | Per download |
| `retry_extraction` | Per download |
| `retry_postprocessing` | Per download |
| `retry_stalled` | Per download |
| `stall_timeout_seconds` | Per download |
| `min_request_interval_ms` | Whole queue |
| `max_request_interval_ms` | Whole queue |
| `per_site_request_delay_ms` | Whole queue |
| `per_site_speed_limits` | Whole queue |
| `bandwidth_schedules` | Whole queue |
| `pause_on_battery` | Whole queue |
| `pause_on_metered` | Whole queue |

## Authentication

| Setting | Acts on |
|---|---|
| `cookie_source` | Per download |
| `cookie_file` | Per download |
| `cookie_profile_id` | Per download |

## Appearance

| Setting | Acts on |
|---|---|
| `dark_mode` | Whole app |
| `theme_mode` | Whole app |
| `theme_preset` | Whole app |
| `accent_color` | Whole app |
| `accent_contrast` | Whole app |
| `accent_source` | Whole app |
| `accent_variant` | Whole app |
| `glass_strength` | Whole app |
| `reduce_transparency` | Whole app |
| `ui_density` | Whole app |
| `ui_font_scale` | Whole app |
| `ui_layout_direction` | Whole app |
| `window_material` | Whole app |
| `fx_theme_fade` | Whole app |
| `fx_titlebar` | Whole app |
| `fx_window_fade` | Whole app |
| `lively_motion` | Whole app |
| `lively_bounce` | Whole app |
| `ui_level` | Whole app |

## Automation

| Setting | Acts on |
|---|---|
| `completion_action` | Whole queue |
| `completion_action_delay_seconds` | Whole queue |
| `post_download_command` | Whole queue |
| `post_download_rules` | Whole queue |
| `cloud_upload_enabled` | Whole app |
| `cloud_remote` | Whole app |
| `cloud_upload_mode` | Whole app |
| `watch_folder_enabled` | Whole app |
| `watch_folder_path` | Whole app |
| `clipboard_monitor` | Whole app |
| `scheduled_start` | Whole queue |
| `scheduled_start_at` | Whole queue |
| `webhook_url` | Whole app |
| `webhook_events` | Whole app |
| `global_hotkey` | Whole app |
| `api_enabled` | Whole app |
| `api_port` | Whole app |
| `lan_enabled` | Whole app |
| `lan_https` | Whole app |
| `auto_verify_enabled` | Whole app |
| `auto_verify_scope` | Whole app |
| `auto_verify_max_size_mb` | Whole app |

## Notifications

| Setting | Acts on |
|---|---|
| `notify_on_complete` | Whole app |
| `notify_only_when_all_done` | Whole app |

## Privacy

| Setting | Acts on |
|---|---|
| `virus_scan` | Whole app |
| `virus_scan_delete` | Whole app |

## General

| Setting | Acts on |
|---|---|
| `auto_check_app_updates` | Whole app |
| `app_update_channel` | Whole app |
| `close_behavior` | Whole app |
| `minimize_to_tray` | Whole app |
| `start_with_windows` | Whole app |
| `start_app_for_browser` | Whole app |
