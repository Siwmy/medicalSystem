/* ========== 通用工具函数 ========== */

function formatTime(ts) {
    return new Date(ts * 1000).toLocaleTimeString('zh-CN', {hour: '2-digit', minute: '2-digit'});
}

function getStatusInfo(metric, value) {
    const ranges = {
        heart_rate: {low: 50, high: 120, name: '心率'},
        blood_pressure_systolic: {low: 90, high: 160, name: '收缩压'},
        blood_pressure_diastolic: {low: 60, high: 100, name: '舒张压'},
        blood_oxygen: {low: 93, high: 100, name: '血氧'},
        temperature: {low: 35.5, high: 37.8, name: '体温'},
    };
    const r = ranges[metric];
    if (!r) return {status: 'normal', text: '正常', cls: 'status-normal'};
    if (value < r.low || value > r.high) {
        const dir = value < r.low ? '偏低' : '偏高';
        return {status: 'danger', text: `${dir}`, cls: 'status-danger'};
    }
    const warnLow = r.low * 1.1;
    const warnHigh = r.high * 0.9;
    if (metric === 'heart_rate' && (value < 55 || value > 100)) {
        return {status: 'warning', text: '注意', cls: 'status-warning'};
    }
    if (metric === 'blood_oxygen' && value < 95) {
        return {status: 'warning', text: '偏低', cls: 'status-warning'};
    }
    return {status: 'normal', text: '正常', cls: 'status-normal'};
}

function drawLineChart(canvasId, data, color, opts = {}) {
    const canvas = document.getElementById(canvasId);
    if (!canvas || data.length < 2) return;

    const ctx = canvas.getContext('2d');
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    canvas.width = rect.width * dpr;
    canvas.height = rect.height * dpr;
    ctx.scale(dpr, dpr);

    const w = rect.width, h = rect.height;
    const pad = {top: 10, right: 10, bottom: 24, left: 36};
    const cw = w - pad.left - pad.right;
    const ch = h - pad.top - pad.bottom;

    const values = data.map(d => d.value);
    let min = opts.min ?? Math.min(...values);
    let max = opts.max ?? Math.max(...values);
    if (max === min) { max += 1; min -= 1; }
    const range = max - min;

    ctx.clearRect(0, 0, w, h);

    // 网格线
    ctx.strokeStyle = 'rgba(255,255,255,0.05)';
    ctx.lineWidth = 1;
    for (let i = 0; i <= 4; i++) {
        const y = pad.top + (ch / 4) * i;
        ctx.beginPath();
        ctx.moveTo(pad.left, y);
        ctx.lineTo(w - pad.right, y);
        ctx.stroke();

        const val = max - (range / 4) * i;
        ctx.fillStyle = 'rgba(255,255,255,0.3)';
        ctx.font = '10px Inter';
        ctx.textAlign = 'right';
        ctx.fillText(val.toFixed(opts.decimals ? 1 : 0), pad.left - 6, y + 3);
    }

    // 时间标签
    if (data.length > 1) {
        ctx.fillStyle = 'rgba(255,255,255,0.3)';
        ctx.font = '10px Inter';
        ctx.textAlign = 'center';
        const first = new Date(data[0].time * 1000);
        const last = new Date(data[data.length - 1].time * 1000);
        ctx.fillText(first.toLocaleTimeString('zh-CN', {hour:'2-digit',minute:'2-digit'}), pad.left, h - 4);
        ctx.fillText(last.toLocaleTimeString('zh-CN', {hour:'2-digit',minute:'2-digit'}), w - pad.right, h - 4);
    }

    // 数据线
    ctx.beginPath();
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.lineJoin = 'round';

    const points = values.map((v, i) => ({
        x: pad.left + (i / (values.length - 1)) * cw,
        y: pad.top + ch - ((v - min) / range) * ch
    }));

    points.forEach((p, i) => {
        i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y);
    });
    ctx.stroke();

    // 渐变填充
    const grad = ctx.createLinearGradient(0, pad.top, 0, pad.top + ch);
    grad.addColorStop(0, color + '40');
    grad.addColorStop(1, color + '05');
    ctx.lineTo(points[points.length - 1].x, pad.top + ch);
    ctx.lineTo(points[0].x, pad.top + ch);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    // 最新值点
    const last = points[points.length - 1];
    ctx.beginPath();
    ctx.arc(last.x, last.y, 4, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.beginPath();
    ctx.arc(last.x, last.y, 7, 0, Math.PI * 2);
    ctx.strokeStyle = color + '40';
    ctx.lineWidth = 2;
    ctx.stroke();
}
