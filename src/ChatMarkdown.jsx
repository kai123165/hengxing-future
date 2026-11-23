import React from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
const plugins=[remarkGfm];
export default React.memo(function ChatMarkdown({children}){return <div className="chat-markdown"><Markdown remarkPlugins={plugins}>{children}</Markdown></div>});
