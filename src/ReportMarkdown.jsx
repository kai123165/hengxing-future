import React from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

const plain=node=>React.Children.toArray(node).map(child=>typeof child==='string'||typeof child==='number'?String(child):React.isValidElement(child)?plain(child.props.children):'').join('');
function Callout({children}){
 const text=plain(children).trim();
 const kind=/^(出发前必须确认|乘车信息待补全)/.test(text)?'warning':text.startsWith('乘车重点')?'rail':text.startsWith('贴心提醒')?'tip':text.startsWith('费用提醒')?'cost':text.startsWith('今日主线')?'day':'summary';
 return <blockquote className={'report-callout-box callout-'+kind}>{children}</blockquote>;
}
function Table({children,...props}){
 const text=plain(children);
 const kind=text.includes('席别 / 单人票价 / 余票')?'rail-table':text.includes('计费口径')?'budget-table':'schedule-table';
 return <div className={'report-table-scroll '+kind}><table {...props}>{children}</table></div>;
}
export default function ReportMarkdown({children}){
 return <Markdown remarkPlugins={[remarkGfm]} components={{blockquote:({node,...props})=><Callout {...props}/>,table:({node,...props})=><Table {...props}/>}}>{children}</Markdown>;
}
