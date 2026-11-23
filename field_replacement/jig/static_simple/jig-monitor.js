'use strict';

const monitorText = {
  ko: {
    app: '검사기', on: '실행 중', off: '종료 중', camera: '카메라', signal: '신호등',
    ready: '영상 수신 중', connected: '연결됨', waiting: '대기', fault: '장애', disabled: '비활성',
    simulated: '시험 재생', today: '오늘 판정', cycle: '사이클', adjusted: '판정당 노출 조정',
    incidents: '카메라 장애', open: '열기 실패', timeout: '수신 시간 초과',
    acquisition: '영상 수신 오류', no_frames: '새 영상 없음'
  },
  zh: {
    app: '检测器', on: '运行中', off: '正在退出', camera: '相机', signal: '信号灯',
    ready: '图像接收中', connected: '已连接', waiting: '等待', fault: '故障', disabled: '未启用',
    simulated: '试验回放', today: '今日判定', cycle: '周期', adjusted: '每次判定曝光调整',
    incidents: '相机故障', open: '打开失败', timeout: '接收超时',
    acquisition: '图像接收错误', no_frames: '无新图像'
  }
};

function monitorRows(monitor, language) {
  const copy = monitorText[language] || monitorText.ko;
  const number = (value, decimals = 0) => Number.isFinite(value)
    ? new Intl.NumberFormat(language === 'zh' ? 'zh-CN' : 'ko-KR', {maximumFractionDigits: decimals}).format(value)
    : '—';
  const total = ['OK', 'NG', 'INCOMPLETE'].reduce((sum, key) => sum + (monitor.counts[key] || 0), 0);
  const detail = copy[monitor.camera_fault];
  return [
    [copy.app, copy[monitor.running ? 'on' : 'off']],
    [copy.camera, [copy[monitor.camera], detail].filter(Boolean).join(' · ')],
    [copy.signal, copy[monitor.signal]],
    [copy.today, number(total)],
    [copy.cycle, `p50 ${number(monitor.cycle_p50_s, 2)} · p90 ${number(monitor.cycle_p90_s, 2)} s (n=${number(monitor.cycle_samples)})`],
    [copy.adjusted, `${number(monitor.adjustments_per_judgment, 3)} · ${number(monitor.exposure_adjustments)}/${number(monitor.observed_judgments)}`],
    [copy.incidents, number(monitor.camera_faults)]
  ];
}
