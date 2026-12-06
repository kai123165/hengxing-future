import React from 'react';
import './workspace-panels.css';

export function WorkspacePanelHeading({icon: Icon, title, children, actions, tone, level = 'h1'}) {
  const Heading = level;
  return <header className="workspace-panel-heading" data-tone={tone}>
    <div className="workspace-panel-intro">
      <span className="workspace-panel-icon" aria-hidden="true"><Icon size={25}/></span>
      <div><Heading>{title}</Heading><p>{children}</p></div>
    </div>
    {actions && <div className="workspace-panel-actions">{actions}</div>}
  </header>;
}

export function WorkspaceMetrics({items, label}) {
  return <dl className="workspace-panel-metrics" aria-label={label}>
    {items.map(({icon: Icon, label: title, value}) => <div key={title}>
      <Icon size={19} aria-hidden="true"/>
      <dt>{title}</dt>
      <dd>{value}</dd>
    </div>)}
  </dl>;
}
