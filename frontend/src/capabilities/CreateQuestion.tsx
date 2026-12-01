import { useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { capabilities } from '../api/workbench';
import type { Schema } from '../api/workbench';
import { SingleAnswerEditor, singleAnswerError } from './SingleAnswerQuestion';
import type { SingleAnswer } from './SingleAnswerQuestion';

export function CreateQuestion({ created }: { created: (asset: Schema['QuestionDefinition-Output']) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [observation, setObservation] = useState<SingleAnswer>({ target: '', output: [] });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    const issue = singleAnswerError(observation);
    setError(issue);
    if (issue) return;
    setBusy(true);
    try {
      const asset = await capabilities.createQuestion({
        question_id: String(data.get('question_id')).trim(),
        version: String(data.get('version')).trim(),
        name: String(data.get('name')).trim(),
        description: String(data.get('description')),
        observation,
      });
      form.reset();
      setObservation({ target: '', output: [] });
      dialog.current?.close();
      created(asset);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      setBusy(false);
    }
  }

  return <>
    <button className="soft-btn" type="button" onClick={() => dialog.current?.showModal()}>新建观察问题</button>
    <dialog ref={dialog} className="ref-dialog" aria-label="新建观察问题"
      onCancel={(event) => { if (busy) event.preventDefault(); }}>
      <form method="post" action="/api/v1/capabilities/observation-questions" onSubmit={(event) => void submit(event)}>
        <h3>新建观察问题</h3>
        <label className="edit-label">问题 ID<input name="question_id" required spellCheck={false} /></label>
        <label className="edit-label">版本<input name="version" required defaultValue="1" spellCheck={false} /></label>
        <label className="edit-label">平台名称<input name="name" required /></label>
        <label className="edit-label">平台描述<textarea name="description" rows={2} /></label>
        <SingleAnswerEditor value={observation} change={setObservation} />
        {error && <p className="problem" role="alert">{error}</p>}
        <div className="dialog-foot">
          <button type="button" className="soft-btn" disabled={busy} onClick={() => dialog.current?.close()}>取消</button>
          <button type="submit" className="primary-btn" disabled={busy}>创建草稿</button>
        </div>
      </form>
    </dialog>
  </>;
}
