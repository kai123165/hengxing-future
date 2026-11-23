// Editorial examples for the interface preview; these are not live trip results.
export const previewDestinations = [
 {id:'qingdao',city:'青岛',location:'山东 · 青岛',title:'听海，慢一点',subtitle:'沿着海岸，把日子过成喜欢的样子。',tag:'海岸 / 老城',image:'qingdao',alt:'青岛栈桥延伸入海，远处是回澜阁和小青岛',position:'48% 58%',days:[['栈桥与海风','栈桥','大学路','小鱼山'],['红瓦绿树之间','八大关','第二海水浴场','五四广场'],['把蓝色留在记忆里','奥帆中心','海边散步','返程准备']]},
 {id:'xian',city:'西安',location:'陕西 · 西安',title:'走进长安的夜色',subtitle:'在古城的街巷里，找到自己的节奏。',tag:'古城 / 人文',image:'xian-bell',alt:'西安钟楼亮起金色灯光的夜景',position:'50% 50%',days:[['从城墙读懂长安','永宁门','西安城墙','钟楼周边'],['在历史里散步','大雁塔','大慈恩寺周边','大唐不夜城'],['街巷里的烟火气','洒金桥','城内街巷','返程准备']]},
 {id:'jiuzhaigou',city:'九寨沟',location:'四川 · 阿坝州',title:'山水之间，深呼吸',subtitle:'循着一抹湖蓝，走进山林深处。',tag:'山林 / 湖泊',image:'jiuzhaigou',alt:'九寨沟五花海的清澈蓝绿色湖水和秋色森林',position:'50% 54%',days:[['抵达山林之间','抵达沟口','入住休息','适应与准备'],['收藏一整天的湖蓝','五花海','珍珠滩','诺日朗瀑布'],['慢慢告别山谷','早餐与休息','返程接驳','返程准备']]},
 {id:'tianjin',city:'天津',location:'中国 · 天津',title:'沿着海河，漫游',subtitle:'桥、洋楼与夜色，都是停留的理由。',tag:'街巷 / 河岸',image:'tianjin-river',alt:'天津海河两岸的建筑与灯光倒影夜景',position:'50% 53%',days:[['和一座城初次见面','意式风情区','北安桥','海河夜景'],['在洋楼之间慢行','五大道','民园广场','解放北路'],['收集天津的日常','古文化街','海河沿岸','返程准备']]}
];
export function photoPath(d){return `/images/destinations/${d.image}.jpg`}
