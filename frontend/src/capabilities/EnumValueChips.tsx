import { useState } from 'react';
import { Plus, X } from 'lucide-react';

export function EnumValueChips({ values, change }: {
  values: readonly string[];
  change?: (values: string[]) => void;
}) {
  const [value, setValue] = useState('');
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
        onChange={(event) => setValue(event.target.value)} />
      <button type="button" className="soft-btn" disabled={value === '' || values.includes(value)} onClick={() => {
        change([...values, value]);
        setValue('');
      }}><Plus size={14} /> 添加合法值</button>
    </div>}
  </div>;
}
