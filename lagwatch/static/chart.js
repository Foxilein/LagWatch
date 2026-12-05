const HOUR = 60 * 60 * 1000;
const STEPS = 4;
const COMPARISON_DASHES = [[7, 4], [2, 4], [7, 4, 2, 4]];

function latencyScale(series) {
  let highest = 0;
  for (const { key, segments: paths } of series) {
    if (key === 'loss') continue;
    for (const path of paths) {
      for (const point of path) highest = Math.max(highest, point[key]);
    }
  }
  const step = Math.max(1, highest / STEPS);
  const magnitude = 10 ** Math.floor(Math.log10(step));
  const multiplier = [1, 2, 2.5, 5, 10].find(value => value * magnitude >= step);
  return multiplier * magnitude * STEPS;
}

function nearestIndex(timestamps, timestamp) {
  let low = 0;
  let high = timestamps.length - 1;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if (timestamps[middle] < timestamp) low = middle + 1;
    else high = middle;
  }
  if (low > 0 && timestamp - timestamps[low - 1] < timestamps[low] - timestamp) {
    return low - 1;
  }
  return low;
}

function segments(points, metric, gapMs) {
  const result = [];
  let current = [];
  for (const point of points) {
    const previous = current.at(-1);
    if (!Number.isFinite(point[metric]) || (previous && point.timestamp - previous.timestamp > gapMs)) {
      if (current.length) result.push(current);
      current = [];
    }
    if (Number.isFinite(point[metric])) current.push(point);
  }
  if (current.length) result.push(current);
  return result;
}

export class HistoryChart {
  constructor(canvas, tooltip) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.tooltip = tooltip;
    this.selected = null;
    this.keyboard = false;
    canvas.tabIndex = 0;
    tooltip.hidden = true;
    tooltip.setAttribute('aria-live', 'off');

    this.observer = new ResizeObserver(() => this.render());
    this.observer.observe(canvas);
    canvas.addEventListener('pointermove', event => this.handlePointer(event));
    canvas.addEventListener('pointerdown', event => this.handlePointer(event));
    canvas.addEventListener('pointerleave', event => {
      if (event.pointerType !== 'touch') this.clearSelection();
    });
    canvas.addEventListener('pointercancel', () => this.clearSelection());
    canvas.addEventListener('blur', () => this.clearSelection());
    canvas.addEventListener('keydown', event => this.handleKey(event));
  }

  setData({ points = [], start, end, locale, metrics = [], comparisons = [], gapMs = Infinity, bucketMs = 0,
    emptyLabel = '', noValueLabel = '—', ariaLabel = '' }) {
    const selectedTime = this.timeline?.[this.selected];
    this.start = start;
    this.end = Math.max(start + 1, end);
    const lastBucket = bucketMs > 0 ? Math.ceil((this.end - start) / bucketMs) - 1 : 0;
    this.bucketKey = bucketMs > 0
      ? timestamp => Math.min(lastBucket, Math.floor((timestamp - start) / bucketMs))
      : timestamp => timestamp;
    const mainPoints = points.filter(point => Number.isFinite(point.timestamp));
    const primary = metrics.filter(metric => metric.visible !== false)
      .map(metric => ({ ...metric, points: mainPoints, gapMs }));
    const overlays = comparisons.slice(0, COMPARISON_DASHES.length)
      .map((comparison, index) => ({
        ...comparison,
        key: 'latency',
        unit: 'ms',
        dash: comparison.dash?.length ? comparison.dash : COMPARISON_DASHES[index],
        gapMs: comparison.gapMs ?? gapMs,
        points: (comparison.points ?? []).filter(point => Number.isFinite(point.timestamp)),
      }))
      .filter(comparison => comparison.visible !== false);
    const timestampByBucket = new Map();
    this.series = [...primary, ...overlays].map(({ points: samples, gapMs: maxGap, ...metric }) => {
      const paths = segments(samples, metric.key, maxGap);
      const valuesByBucket = new Map();
      for (const path of paths) {
        for (const point of path) {
          const bucket = this.bucketKey(point.timestamp);
          valuesByBucket.set(bucket, point);
          // Each target can be probed at a different time within the same history bucket.
          if (!timestampByBucket.has(bucket)) timestampByBucket.set(bucket, point.timestamp);
        }
      }
      return { ...metric, segments: paths, valuesByBucket };
    });
    this.timeline = [...timestampByBucket.values()].sort((a, b) => a - b);
    this.hasLatency = this.series.some(metric => metric.key !== 'loss');
    this.hasLoss = this.series.some(metric => metric.key === 'loss');
    this.maxLatency = latencyScale(this.series);
    this.emptyLabel = emptyLabel;
    this.noValueLabel = noValueLabel;
    this.number = new Intl.NumberFormat(locale, { maximumFractionDigits: 2 });
    this.date = new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'medium' });
    const timeOptions = { hour: 'numeric', minute: '2-digit' };
    if (this.end - start >= 24 * HOUR) Object.assign(timeOptions, { month: 'short', day: 'numeric' });
    if (this.end - start <= HOUR / 6) timeOptions.second = '2-digit';
    this.time = new Intl.DateTimeFormat(locale, timeOptions);
    this.canvas.setAttribute('aria-label', ariaLabel);
    this.selected = this.timeline.length && Number.isFinite(selectedTime)
      && selectedTime >= start && selectedTime <= end
      ? nearestIndex(this.timeline, selectedTime) : null;
    this.render();
  }

  getX(timestamp) {
    const { left, right } = this.plot;
    return left + (timestamp - this.start) / (this.end - this.start) * (right - left);
  }

  getY(point, metric) {
    const { top, bottom } = this.plot;
    const max = metric.key === 'loss' ? 100 : this.maxLatency;
    return bottom - point[metric.key] / max * (bottom - top);
  }

  handlePointer(event) {
    if (!this.timeline?.length || !this.plot) return;
    const bounds = this.canvas.getBoundingClientRect();
    const { left, right, top, bottom } = this.plot;
    const x = event.clientX - bounds.left;
    const y = event.clientY - bounds.top;
    if (x < left || x > right || y < top || y > bottom) {
      this.clearSelection();
      return;
    }
    const timestamp = this.start + (x - left) / (right - left) * (this.end - this.start);
    const selected = nearestIndex(this.timeline, timestamp);
    if (selected === this.selected && !this.keyboard) return;
    this.keyboard = false;
    this.selected = selected;
    this.render();
  }

  handleKey(event) {
    if (!this.timeline?.length) return;
    const last = this.timeline.length - 1;
    const choices = {
      ArrowLeft: Math.max(0, (this.selected ?? this.timeline.length) - 1),
      ArrowRight: Math.min(last, (this.selected ?? -1) + 1),
      Home: 0,
      End: last,
    };
    if (event.key === 'Escape') {
      this.clearSelection();
    } else if (Object.hasOwn(choices, event.key)) {
      event.preventDefault();
      this.keyboard = true;
      this.selected = choices[event.key];
      this.render();
    }
  }

  clearSelection() {
    if (this.selected === null) return;
    this.selected = null;
    this.render();
  }

  drawGrid(width) {
    const { ctx, plot } = this;
    ctx.strokeStyle = this.colors.grid;
    ctx.fillStyle = this.colors.label;
    ctx.lineWidth = 1;
    ctx.font = '11px system-ui, sans-serif';
    ctx.textBaseline = 'middle';
    for (let index = 0; index <= STEPS; index += 1) {
      const scale = index / STEPS;
      const y = plot.bottom - (plot.bottom - plot.top) * scale;
      ctx.beginPath();
      ctx.moveTo(plot.left, y);
      ctx.lineTo(plot.right, y);
      ctx.stroke();
      if (this.hasLatency) {
        ctx.textAlign = 'right';
        ctx.fillText(this.number.format(this.maxLatency * scale), plot.left - 10, y, plot.left - 12);
      }
      if (this.hasLoss) {
        ctx.textAlign = 'left';
        ctx.fillText(`${this.number.format(100 * scale)}%`, plot.right + 8, y, width - plot.right - 10);
      }
    }
    const tickWidth = this.end - this.start >= 24 * HOUR ? 126 : 75;
    const tickCount = Math.max(2, Math.min(7, Math.floor((plot.right - plot.left) / tickWidth)));
    const tickSize = (plot.right - plot.left) / (tickCount - 1);
    ctx.textBaseline = 'top';
    for (let index = 0; index < tickCount; index += 1) {
      const scale = index / (tickCount - 1);
      const x = plot.left + scale * (plot.right - plot.left);
      ctx.textAlign = index === 0 ? 'left' : index === tickCount - 1 ? 'right' : 'center';
      ctx.fillText(this.time.format(this.start + scale * (this.end - this.start)), x, plot.bottom + 12, tickSize - 5);
    }
  }

  drawSeries(metric) {
    const { ctx, plot } = this;
    ctx.lineWidth = 1.8;
    ctx.lineJoin = 'round';
    ctx.lineCap = metric.dash ? 'butt' : 'round';
    ctx.strokeStyle = metric.color;
    ctx.setLineDash(metric.dash ?? []);
    for (const path of metric.segments) {
      if (path.length === 1) {
        ctx.fillStyle = metric.color;
        ctx.beginPath();
        ctx.arc(this.getX(path[0].timestamp), this.getY(path[0], metric), 2.5, 0, Math.PI * 2);
        ctx.fill();
        continue;
      }
      const trace = () => {
        ctx.moveTo(this.getX(path[0].timestamp), this.getY(path[0], metric));
        for (let index = 1; index < path.length; index += 1) {
          const point = path[index];
          ctx.lineTo(this.getX(point.timestamp), this.getY(point, metric));
        }
      };
      if (metric.key === 'latency' && !metric.dash) {
        const fill = ctx.createLinearGradient(0, plot.top, 0, plot.bottom);
        fill.addColorStop(0, metric.color);
        fill.addColorStop(1, 'transparent');
        ctx.fillStyle = fill;
        ctx.globalAlpha = 0.18;
        ctx.beginPath();
        trace();
        ctx.lineTo(this.getX(path.at(-1).timestamp), plot.bottom);
        ctx.lineTo(this.getX(path[0].timestamp), plot.bottom);
        ctx.closePath();
        ctx.fill();
        ctx.globalAlpha = 1;
      }
      ctx.beginPath();
      trace();
      ctx.stroke();
    }
  }

  showSelection(width, height) {
    const timestamp = this.timeline[this.selected];
    if (timestamp === undefined) {
      this.tooltip.hidden = true;
      return;
    }
    const { ctx, plot, tooltip } = this;
    const x = this.getX(timestamp);
    const bucket = this.bucketKey(timestamp);
    ctx.strokeStyle = this.colors.crosshair;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.setLineDash([4, 4]);
    ctx.moveTo(x, plot.top);
    ctx.lineTo(x, plot.bottom);
    ctx.stroke();
    ctx.setLineDash([]);

    const heading = document.createElement('strong');
    heading.className = 'chart-tooltip-time';
    heading.textContent = this.date.format(timestamp);
    const details = document.createElement('dl');
    for (const metric of this.series) {
      const point = metric.valuesByBucket.get(bucket);
      const row = document.createElement('div');
      const label = document.createElement('dt');
      const number = document.createElement('dd');
      label.textContent = metric.label;
      number.textContent = this.noValueLabel;
      if (point) {
        number.textContent = `${this.number.format(point[metric.key])} ${metric.unit}`;
        ctx.fillStyle = metric.color;
        ctx.beginPath();
        ctx.arc(this.getX(point.timestamp), this.getY(point, metric), 3.5, 0, Math.PI * 2);
        ctx.fill();
      }
      row.append(label, number);
      details.append(row);
    }
    tooltip.setAttribute('aria-live', this.keyboard ? 'polite' : 'off');
    tooltip.hidden = false;
    tooltip.replaceChildren(heading, details);
    const box = tooltip.getBoundingClientRect();
    const left = x + box.width + 12 <= width ? x + 12 : x - box.width - 12;
    tooltip.style.left = `${Math.max(4, Math.min(left, width - box.width - 4))}px`;
    tooltip.style.top = `${Math.max(4, Math.min(plot.top + 6, height - box.height - 4))}px`;
  }

  render() {
    if (!this.series || !this.ctx) return;
    const { canvas, ctx } = this;
    const { width, height } = canvas.getBoundingClientRect();
    if (width < 100 || height < 70) return;
    const density = Math.min(window.devicePixelRatio || 1, 2);
    const scaledWidth = Math.round(width * density);
    const scaledHeight = Math.round(height * density);
    if (canvas.width !== scaledWidth || canvas.height !== scaledHeight) {
      canvas.width = scaledWidth;
      canvas.height = scaledHeight;
    }
    ctx.setTransform(density, 0, 0, density, 0, 0);
    ctx.clearRect(0, 0, width, height);
    ctx.font = '11px system-ui, sans-serif';
    const style = getComputedStyle(canvas);
    this.colors = {
      grid: style.getPropertyValue('--chart-grid').trim() || 'rgba(125, 145, 164, 0.2)',
      label: style.getPropertyValue('--chart-label').trim() || '#8090a2',
      crosshair: style.getPropertyValue('--chart-crosshair').trim() || '#8090a2',
    };
    this.plot = {
      left: this.hasLatency ? Math.ceil(ctx.measureText(this.number.format(this.maxLatency)).width) + 14 : 8,
      right: width - (this.hasLoss ? 42 : 8),
      top: 12,
      bottom: height - 33,
    };
    this.drawGrid(width);
    if (!this.series.some(metric => metric.segments.length)) {
      ctx.font = '13px system-ui, sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(this.emptyLabel, (this.plot.left + this.plot.right) / 2,
        (this.plot.top + this.plot.bottom) / 2, this.plot.right - this.plot.left - 16);
    }
    ctx.save();
    ctx.beginPath();
    ctx.rect(this.plot.left - 4, this.plot.top - 4, this.plot.right - this.plot.left + 8,
      this.plot.bottom - this.plot.top + 8);
    ctx.clip();
    this.series.forEach(metric => this.drawSeries(metric));
    this.showSelection(width, height);
    ctx.restore();
  }
}
