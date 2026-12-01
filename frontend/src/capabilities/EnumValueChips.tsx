import { useState } from 'react';
import { Plus, X } from 'lucide-react';

export function EnumValueChips({ values, change, strict = false }: {
  values: readonly string[];
  change?: (values: string[]) => void;
  strict?: boolean;
}) {
  const [value, setValue] = useState('');
  const [error, setError] = useState('');
  function add() {
    if (!change) return;
    if (strict) {
      if (!value || Array.from(value).length > 48 || /\s|[\p{Cc}\p{Cf}\p{Cs}\u0085]/u.test(value)) {
        setError('枚举标签须为 1–48 字，且不能包含空白或控制字符。');
        return;
      }
      if (value !== 'unknown' && value.toLowerCase() === 'unknown') {
        setError('不确定答案请使用小写 unknown。');
        return;
      }
      if (values.includes(value) || values.length >= 32) {
        setError('枚举标签不能重复，每题最多 32 项。');
        return;
      }
    }
    change([...values, value]);
    setValue('');
    setError('');
  }
  return <div className="enum-values">
    <div className="enum-chips" aria-label="合法值">
      {values.map((item) => <span className="enum-chip" key={item}>
        <span>{item === '' ? '（空字符串）' : item}</span>
        {change && <button type="button" aria-label={'移除合法值 ' + item}
          onClick={() => change(values.filter((entry) => entry !== item))}><X size={13} /></button>}
      </span>)}
    </div>
    {change && <div className="enum-add">
      <textarea rows={1} aria-label="新增合法值" placeholder="输入合法值" value={value}
        aria-invalid={error ? true : undefined}
        onChange={(event) => { setValue(event.target.value); setError(''); }}
        onKeyDown={(event) => {
          if (strict && event.key === 'Enter' && !event.nativeEvent.isComposing) {
            event.preventDefault();
            add();
          }
        }} />
      <button type="button" className="soft-btn" disabled={!strict && (value === '' || values.includes(value))}
        onClick={add}><Plus size={14} /> 添加合法值</button>
    </div>}
    {error && <p role="alert">{error}</p>}
  </div>;
}
