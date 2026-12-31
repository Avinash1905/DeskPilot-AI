import React, { useState } from "react";
import type { NoteItem } from "../types";

export interface NotesWidgetProps {
  notes: NoteItem[];
  onCreateNote: (title: string, content: string) => Promise<void>;
  onDeleteNote: (noteId: string) => Promise<void>;
}

export const NotesWidget: React.FC<NotesWidgetProps> = ({
  notes,
  onCreateNote,
  onDeleteNote,
}) => {
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [busy, setBusy] = useState(false);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!title.trim()) return;
    setBusy(true);
    try {
      await onCreateNote(title.trim(), content.trim());
      setTitle("");
      setContent("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-label="Workspace Notes" className="panel">
      <h2>Notes</h2>
      <form onSubmit={handleSubmit}>
        <input
          aria-label="Note title"
          type="text"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Note title"
          disabled={busy}
        />
        <textarea
          aria-label="Note content"
          value={content}
          onChange={(e) => setContent(e.target.value)}
          placeholder="Quick note..."
          disabled={busy}
        />
        <button type="submit" disabled={busy || !title.trim()}>
          Save Note
        </button>
      </form>

      {notes.length === 0 ? (
        <p>No notes yet.</p>
      ) : (
        <ul>
          {notes.map((note) => (
            <li key={note.id}>
              <strong>{note.title}</strong>
              {note.content && <p>{note.content}</p>}
              <button type="button" onClick={() => void onDeleteNote(note.id)}>
                Delete
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
};
