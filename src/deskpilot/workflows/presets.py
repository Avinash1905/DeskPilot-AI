"""Built-in library of reusable desktop automation routine presets."""

from __future__ import annotations

from dataclasses import dataclass

from deskpilot.workflows.base import StepType, WorkflowDefinition, WorkflowStep


@dataclass(frozen=True, slots=True)
class PresetMetadata:
    """Catalog metadata describing a reusable workflow preset."""

    preset_id: str
    title: str
    category: str
    summary: str
    tags: tuple[str, ...] = ()


def _morning_startup_preset() -> WorkflowDefinition:
    return WorkflowDefinition(
        workflow_id="preset-morning-startup",
        name="Morning Workspace Startup",
        description="Open core tools, sync calendar agenda, and display a morning briefing.",
        variables={"workspace_dir": "~/workspace", "calendar_window_hours": 12},
        steps=[
            WorkflowStep(
                step_id="check_network",
                name="Check network connectivity",
                step_type=StepType.ACTION,
                action="system.check_network",
            ),
            WorkflowStep(
                step_id="sync_calendar",
                name="Sync today's calendar events",
                step_type=StepType.ACTION,
                action="calendar.list_upcoming",
                params={"hours": "{{ calendar_window_hours }}"},
                depends_on=["check_network"],
            ),
            WorkflowStep(
                step_id="open_editor",
                name="Launch primary editor",
                step_type=StepType.ACTION,
                action="apps.launch",
                params={"app": "editor", "path": "{{ workspace_dir }}"},
                depends_on=["check_network"],
            ),
            WorkflowStep(
                step_id="notify_briefing",
                name="Send morning summary notification",
                step_type=StepType.NOTIFY,
                action="notify.toast",
                params={"title": "Good morning", "body": "{{ sync_calendar.summary }}"},
                depends_on=["sync_calendar", "open_editor"],
            ),
        ],
    )


def _downloads_organizer_preset() -> WorkflowDefinition:
    return WorkflowDefinition(
        workflow_id="preset-downloads-organizer",
        name="Downloads Folder Organizer",
        description="Categorize downloaded files by extension and archive stale installers.",
        variables={"downloads_dir": "~/Downloads", "archive_days": 30},
        steps=[
            WorkflowStep(
                step_id="scan_downloads",
                name="Scan Downloads directory",
                step_type=StepType.ACTION,
                action="fs.list",
                params={"path": "{{ downloads_dir }}"},
            ),
            WorkflowStep(
                step_id="sort_documents",
                name="Move documents and images into subfolders",
                step_type=StepType.ACTION,
                action="fs.organize_by_extension",
                params={"path": "{{ downloads_dir }}"},
                depends_on=["scan_downloads"],
            ),
            WorkflowStep(
                step_id="archive_installers",
                name="Archive installers older than threshold",
                step_type=StepType.ACTION,
                action="fs.archive_old",
                params={"path": "{{ downloads_dir }}", "days": "{{ archive_days }}"},
                depends_on=["sort_documents"],
            ),
        ],
    )


def _focus_mode_preset() -> WorkflowDefinition:
    return WorkflowDefinition(
        workflow_id="preset-focus-mode",
        name="Deep Focus Mode",
        description="Silence notifications, close distracting apps, and start a focus timer.",
        variables={"duration_minutes": 50},
        steps=[
            WorkflowStep(
                step_id="enable_dnd",
                name="Enable Do Not Disturb",
                step_type=StepType.ACTION,
                action="system.set_dnd",
                params={"enabled": True},
            ),
            WorkflowStep(
                step_id="close_distractions",
                name="Close configured distracting windows",
                step_type=StepType.ACTION,
                action="apps.close_group",
                params={"group": "social"},
                continue_on_error=True,
            ),
            WorkflowStep(
                step_id="start_timer",
                name="Start Pomodoro focus timer",
                step_type=StepType.ACTION,
                action="timer.start",
                params={"minutes": "{{ duration_minutes }}", "label": "Deep Focus"},
                depends_on=["enable_dnd"],
            ),
        ],
    )


def _workspace_backup_preset() -> WorkflowDefinition:
    return WorkflowDefinition(
        workflow_id="preset-workspace-backup",
        name="Workspace Snapshot Backup",
        description="Compress active project files and record checksums in the backup folder.",
        variables={"source_dir": "~/workspace", "backup_dir": "~/backups"},
        steps=[
            WorkflowStep(
                step_id="verify_paths",
                name="Verify source and destination paths",
                step_type=StepType.ACTION,
                action="fs.verify_dirs",
                params={"source": "{{ source_dir }}", "dest": "{{ backup_dir }}"},
            ),
            WorkflowStep(
                step_id="create_archive",
                name="Create timestamped zip archive",
                step_type=StepType.ACTION,
                action="fs.create_archive",
                params={"source": "{{ source_dir }}", "dest": "{{ backup_dir }}"},
                depends_on=["verify_paths"],
            ),
            WorkflowStep(
                step_id="checksum_verify",
                name="Verify archive SHA-256 checksum",
                step_type=StepType.ACTION,
                action="fs.verify_checksum",
                params={"archive": "{{ create_archive.path }}"},
                depends_on=["create_archive"],
            ),
        ],
    )


def _end_of_day_preset() -> WorkflowDefinition:
    return WorkflowDefinition(
        workflow_id="preset-end-of-day",
        name="End-of-Day Wrapup",
        description="Save open notes, generate daily summary, and restore notification settings.",
        steps=[
            WorkflowStep(
                step_id="disable_dnd",
                name="Disable Do Not Disturb",
                step_type=StepType.ACTION,
                action="system.set_dnd",
                params={"enabled": False},
            ),
            WorkflowStep(
                step_id="flush_notes",
                name="Persist scratchpad notes",
                step_type=StepType.ACTION,
                action="notes.save_all",
            ),
            WorkflowStep(
                step_id="daily_summary",
                name="Generate end-of-day briefing",
                step_type=StepType.NOTIFY,
                action="briefing.generate",
                depends_on=["flush_notes"],
            ),
        ],
    )


class PresetLibrary:
    """In-memory catalog of built-in and custom desktop workflow presets."""

    def __init__(self, *, load_defaults: bool = True) -> None:
        self._catalog: dict[str, tuple[PresetMetadata, WorkflowDefinition]] = {}
        if load_defaults:
            self._register_defaults()

    def register(self, metadata: PresetMetadata, definition: WorkflowDefinition) -> None:
        """Add or overwrite a preset entry in the library."""
        self._catalog[metadata.preset_id] = (metadata, definition)

    def list_metadata(
        self,
        *,
        category: str | None = None,
        tag: str | None = None,
    ) -> list[PresetMetadata]:
        """List preset metadata entries filtered by optional category or tag."""
        items: list[PresetMetadata] = []
        for meta, _ in self._catalog.values():
            if category is not None and meta.category != category:
                continue
            if tag is not None and tag not in meta.tags:
                continue
            items.append(meta)
        return sorted(items, key=lambda m: m.preset_id)

    def instantiate(
        self,
        preset_id: str,
        *,
        workflow_id: str | None = None,
        variable_overrides: dict[str, object] | None = None,
    ) -> WorkflowDefinition:
        """Return a deep-cloned ``WorkflowDefinition`` customized for the user."""
        if preset_id not in self._catalog:
            raise KeyError(f"Unknown workflow preset: '{preset_id}'")
        _, template = self._catalog[preset_id]
        cloned = WorkflowDefinition.from_dict(template.to_dict())
        if workflow_id is not None:
            cloned.workflow_id = workflow_id
        if variable_overrides:
            cloned.variables.update(variable_overrides)
        return cloned

    def _register_defaults(self) -> None:
        defaults = [
            (
                PresetMetadata(
                    "morning_startup",
                    "Morning Workspace Startup",
                    "productivity",
                    "Open daily tools and deliver a morning briefing.",
                    ("startup", "calendar", "daily"),
                ),
                _morning_startup_preset(),
            ),
            (
                PresetMetadata(
                    "downloads_organizer",
                    "Downloads Folder Organizer",
                    "filesystem",
                    "Sort downloads by file type and archive old installers.",
                    ("cleanup", "files"),
                ),
                _downloads_organizer_preset(),
            ),
            (
                PresetMetadata(
                    "focus_mode",
                    "Deep Focus Mode",
                    "productivity",
                    "Silence alerts and launch a distraction-free focus session.",
                    ("focus", "timer"),
                ),
                _focus_mode_preset(),
            ),
            (
                PresetMetadata(
                    "workspace_backup",
                    "Workspace Snapshot Backup",
                    "maintenance",
                    "Archive workspace directories and verify checksum integrity.",
                    ("backup", "safety"),
                ),
                _workspace_backup_preset(),
            ),
            (
                PresetMetadata(
                    "end_of_day",
                    "End-of-Day Wrapup",
                    "productivity",
                    "Save notes, reset alerts, and produce a daily summary.",
                    ("wrapup", "daily"),
                ),
                _end_of_day_preset(),
            ),
        ]
        for meta, definition in defaults:
            self.register(meta, definition)
