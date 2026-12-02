import type { ReactNode } from 'react';
import type { Schema } from '../api/workbench';
import { InputText } from '../capabilities/N04ModelInput';
import { objectFields, previewText, strings } from '../previewFields';
import { ObservationSimulation } from './ObservationSimulation';
import { N02RoutingEvidence } from './N02RoutingEvidence';
import { scenePreviewModels } from './scenePreviewModels';

export const nodes = [
  ['n01', 'N01 质量门禁规则预览'],
  ['n02', 'N02 触发与路由规则预览'],
  ['n03', 'N03 模型输入预览'],
  ['n04', 'N04 VLM 问项与输出预览'],
  ['n05', 'N05 工具入参预览'],
  ['n06', 'N06 判定与映射规则预览'],
] as const;
export type Node = typeof nodes[number][0];

const unavailable: Record<Node, string> = {
  n01: '质量条件来自工程编译与节点绑定。',
  n02: '触发与分流规则待工程编译。实际命中由运行记录证明。',
  n03: '定位短语来自签发的工程配置。',
  n04: '可执行问项目录和输出约束待编译。',
  n05: '工具参数模板和执行配置待编译。',
  n06: '判定 AST、排名和映射行为待编译。',
};

export function SceneNodePreviews({ compiled, snapshot, metadata }: {
  compiled?: Schema['SceneCompiledPreview'];
  snapshot?: Schema['DeclarativeSnapshot'];
  metadata?: (node: Node) => ReactNode;
}) {
  const content = compiled && compiledNodes(compiled, snapshot);
  return <div className="scene-node-list">
    {nodes.map(([node, title]) => <details key={node} className="scene-node" data-node={node}>
      <summary>{title}</summary>
      <div className="scene-node-body">
        <p className="validation-muted">{compiled ? '来源 · 精确编译产物' : '来源 · 等待编译产物'}</p>
        {content?.[node] ?? <p>{unavailable[node]}</p>}
        {metadata?.(node)}
      </div>
    </details>)}
  </div>;
}

function compiledNodes({ bundle, observation }: Schema['SceneCompiledPreview'],
  snapshot?: Schema['DeclarativeSnapshot']): Record<Node, ReactNode> {
  const { quality, trigger, grounding, tools, judgment, routingLabels } = scenePreviewModels(bundle, snapshot);
  return {
    n01: <>
      <dl>
        <dt>最小宽高</dt><dd>{quality.resolution?.join(' × ') ?? '未设阈值'}</dd>
        <dt>最小可用区域比例</dt><dd>{quality.usableArea ?? '未设阈值'}</dd>
        <dt>允许的模糊范围</dt><dd>{quality.blur?.join(' 至 ') ?? '未设阈值'}</dd>
        <dt>允许的遮挡比例</dt><dd>{quality.occlusion ?? '未设阈值'}</dd>
      </dl>
      <p>质量接受时放行，质量拒绝时拦截。{quality.degraded === 'reject' ? '质量降级时拦截。' : '质量降级时继续。'}</p>
    </>,
    n02: trigger ? <>
      {!trigger.criteria.length && <p>未启用规则。运行可跳过触发与后续节点。</p>}
      {trigger.ruleProbability && <p>规则概率路由 · Candidate condition 来自精确编译的候选定义。下方为业务字段投影。</p>}
      {trigger.subjectRouting && <p>主体路由 · 宿主按已安装的主体标签门槛识别主体，再与下列规则适用范围匹配。</p>}
      {!trigger.ruleProbability && !trigger.subjectRouting && <p>当前编译未提供可解析的宿主路由协议。下列内容为规则适用范围。</p>}
      {trigger.criteria.length > 0 && <ul>{trigger.criteria.map((row, i) => <li key={i}>
        {row.name && <strong>{row.name}</strong>}
        <p>适用目标 {row.subjects.map((name) => name ?? '精确主体待解析').join('、')}</p>
        {trigger.ruleProbability && (row.candidate ? <InputText label="规则概率 · Candidate condition"
          text={JSON.stringify(row.candidate, null, 2)} /> : <p>此候选定义没有可预览的业务条件。</p>)}
      </li>)}</ul>}
      {trigger.policy ? <dl>
        <dt>编译配置默认路由模式</dt><dd>{trigger.policy.defaultMode ?? '编译产物未提供'}</dd>
        {trigger.policy.modes.length > 0 && <><dt>可选模式</dt><dd>{trigger.policy.modes.join('、')}</dd></>}
        {trigger.ruleProbability && <>
          <dt>规则概率分支 · 主体阈值</dt><dd>{trigger.policy.subjectThreshold ?? '编译产物未提供'}</dd>
          <dt>规则概率分支 · 规则阈值</dt><dd>{trigger.policy.ruleThreshold ?? '编译产物未提供'}</dd>
        </>}
        {trigger.policy.gates.length > 0 && <><dt>准入原因</dt><dd>{trigger.policy.gates.join('、')}</dd></>}
        {trigger.policy.labels.length > 0 && <><dt>路由匹配标签</dt><dd>{trigger.policy.labels.join('、')}</dd></>}
      </dl> : <p>未解析到唯一的已编译路由策略。有效阈值依安装宿主。</p>}
      <p>实际模式、命中与分流以选中帧的 N02 回执为准。零规则命中时进入 Clean Frame。</p>
      <N02RoutingEvidence bundle={bundle} labels={routingLabels} />
    </> : <p>当前编译产物缺少运行图，N02 未接入。</p>,
    n03: grounding?.length ? <>
      <p>编译定位输入按假定或实发的命中主体选用。部署渲染格式由已安装适配器确定。</p>
      <ol>{grounding.map((row, i) => <li key={i}>
        {row.businessLabel && <p>业务主体标签 · {row.businessLabel}</p>}
        <p>{row.description ? <>工程目标描述 · {row.description}</> : '未提供独立的物理目标描述。'}</p>
        {row.terms.length > 0 ? <ol aria-label="按消费顺序的检测短语">
          {row.terms.map((term, index) => <li key={index}>{term}</li>)}
        </ol> : <p>此工程配置未提供可显示的检测短语。</p>}
      </li>)}</ol>
    </> : <p>定位输入未配置或该节点省略。</p>,
    n04: <><ObservationCatalog observation={observation} />
      <ObservationSimulation bundle={bundle} preview={observation} /></>,
    n05: tools.length ? <>
      <p>参数为编译模板。依赖前序工具的实参和最终调用结果在运行时确定。</p>
      {tools.map((step, index) => <section key={index}>
        <h4>{step.name ?? `工具步骤 ${index + 1}`}</h4>
        <p>作用域 {step.scope} · {step.timeoutMs ? `请求超时 ${step.timeoutMs} ms` : '执行绑定未解析'}</p>
        {step.inputsFromPrevious > 0 && <p>依赖 {step.inputsFromPrevious} 个前序步骤</p>}
        <InputText label="参数模板" text={JSON.stringify(step.args, null, 2)} />
        {step.condition && <InputText label="执行条件" text={JSON.stringify(step.condition, null, 2)} />}
      </section>)}
    </> : <p>编译工具步骤为 0。该节点无工具调用。</p>,
    n06: <>
      <section aria-label="模型评分路径">
      <h4>{judgment.path === 'object' ? 'ObjectMatch · 对象规则评分'
        : judgment.path === 'jev' ? 'JEV · 联合判定' : '模型评分路径待解析'}</h4>
      {judgment.path !== 'unknown' && <p>模型判据来自精确编译的候选定义。下方为业务字段投影。</p>}
      {judgment.path === 'object' ? <p>对象–规则评分。分数达到 {judgment.threshold} 的规则按分数降序、同分按类别排序。输入或评分不全时待定。</p>
        : judgment.path === 'jev' ? <>
          <p>激活类别达到 {judgment.threshold} 后，按分数降序、同分按类别排序，取前 {judgment.topK} 项。</p>
          <table><caption>非违规分数映射</caption><tbody>
            <tr><th scope="row">有候选，首项分数高出至少 {judgment.margin}</th><td>违规</td></tr>
            <tr><th scope="row">有候选，非违规分数高出至少 {judgment.margin}</th><td>非违规</td></tr>
            <tr><th scope="row">有候选，分差不足或同分</th><td>不确定</td></tr>
            <tr><th scope="row">无候选，非违规分数达到 {judgment.emptyThreshold}</th><td>非违规</td></tr>
            <tr><th scope="row">无候选，非违规分数低于 {judgment.emptyThreshold}</th><td>不确定</td></tr>
          </tbody></table>
        </> : <p>此版本未提供可解析的 N06 运行协议。</p>}
      {judgment.path !== 'unknown' && judgment.categories.map((row, i) => <section key={i}>
        <h4>{row.name || `启用类别 ${i + 1}`}</h4>
        {!row.criterion ? <p>未解析到此规则的模型条件。</p> : judgment.criterionMode === 'native_when'
          ? (row.criterion.when
            ? <InputText label="原生 JEV 物理判据" text={row.criterion.when} />
            : <p>原生 JEV 判据缺失。</p>)
          : <InputText label="模型判据 · 业务字段投影" text={JSON.stringify(row.criterion, null, 2)} />}
      </section>)}
      </section>
      <section aria-label="独立 AST 判定">
        <h4>独立 AST · 编译表达式</h4>
        <p>独立执行并归档规则表达式。输入来自已核对的观察和工具事实。</p>
        {judgment.categories.map((row, i) => <section key={i}>
          <h4>{row.name || `启用类别 ${i + 1}`}</h4>
          <InputText label="AST 判定表达式" text={row.expression} />
        </section>)}
      </section>
      <section aria-label="Comparator 路径">
        <h4>Comparator</h4>
        <p>{judgment.path === 'object' ? 'ObjectMatch 分支跳过 Comparator。'
          : judgment.path === 'jev' ? '联合 JEV 结果与独立 AST 归档按冻结优先级比较。'
            : '协议待解析。'}</p>
      </section>
      <p>实际判定结果由运行输入和回执确定。</p>
    </>,
  };
}

export function ObservationCatalog({ observation }: { observation: Schema['SceneObservationPreview'] }) {
  if (observation.coordinate_catalog) return <>
    <p>固定指令及当前场景的完整模型题库。单片返回约束按本片任务生成。</p>
    <InputText label="L1 固定指令" text={previewText(observation.system_prompt)} />
    <ol aria-label="L2 场景题库">{Object.entries(observation.coordinate_catalog).flatMap(([key, item]) => {
      const { target, output } = objectFields(item);
      if (!/^Q[0-9]{6,}$/.test(key) || typeof target !== 'string') return [];
      return <li key={key}><strong>{key}</strong> · {previewText(target)}
        <p>返回枚举 · {strings(output).join('、')}</p>
      </li>;
    })}</ol>
  </>;
  return <>
    <p>历史联合观察按目标和激活问项生成请求。编译内容来自历史问项及字段声明。</p>
    {observation.question_groups.map((group) => <section key={group.question_index}>
      <h4>问项 {group.question_index + 1}</h4>
      {group.guidance.map((line, i) => <p key={i}>{previewText(line)}</p>)}
      {observation.lines.slice(group.first_line, group.first_line + group.line_count).map((row) => (
        <InputText key={row.field_key} label="期望输出字段" text={previewText(row.text)} />
      ))}
    </section>)}
    {!observation.question_groups.length && <p>没有已编译的历史问项。</p>}
  </>;
}
