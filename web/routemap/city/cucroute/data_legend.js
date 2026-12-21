/**
 * CGo OpenMap - 黎安试验区 图例
 */
const LEGEND_CONFIG = [
  { type: 'title', title: '摆渡车（有轨电车样式）', subtitle: 'Shuttle Buses', marginTop: 8 },
  { type: 'grid', cols: 1, items: [
    { targets: ['L1'], name: '1号线' },
    { targets: ['L2'], name: '2号线' },
    { targets: ['TEACHER'], name: '教师专线' }
  ] },
  { type: 'title', title: '公交与通勤（地铁样式）', subtitle: 'Bus & County Commuting', marginTop: 12 },
  { type: 'grid', cols: 1, items: [
    { targets: ['BUS'], name: '陵水公交' },
    { targets: ['COUNTY'], name: '县城通勤专线' }
  ] }
];
window.LEGEND_CONFIG = LEGEND_CONFIG;
