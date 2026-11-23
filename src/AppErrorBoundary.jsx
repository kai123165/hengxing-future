import React from 'react';

export default class AppErrorBoundary extends React.Component {
 state={failed:false};
 static getDerivedStateFromError(){return {failed:true}}
 render(){
  if(this.state.failed)return <main style={{maxWidth:600,margin:'15vh auto',padding:24}} role="alert"><h2>页面暂时未能显示</h2><p>对话和查询记录已保留，重新打开即可继续查看。</p><button className="primary" onClick={()=>window.location.reload()}>重新打开对话</button></main>;
  return this.props.children;
 }
}
