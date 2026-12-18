import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { AssistantMarkdown } from './AssistantMarkdown';

describe('智能财税助手安全排版渲染器', () => {
  it('正确渲染财务对比表格、标题、加粗金额与列表，且数字列带右对齐类名', () => {
    const sample = [
      '### 1. 2026年12月集团对比',
      '| 公司名称 | 收入合计（元） | 净结余（元） |',
      '|---|---|---|',
      '| 宁波澄光 | 670,303.97 | 69,269.12 |',
      '',
      '- 科目 `5602` 为 **管理费用**',
      '1. 待复核 1 份凭证',
    ].join('\n');

    const html = renderToStaticMarkup(createElement(AssistantMarkdown, { content: sample }));
    expect(html).toContain('<h4 class="ga-md-heading">1. 2026年12月集团对比</h4>');
    expect(html).toContain('<table class="ga-md-table">');
    expect(html).toContain('<td class="is-num">670,303.97</td>');
    expect(html).toContain('<td class="is-num">69,269.12</td>');
    expect(html).toContain('<code class="ga-md-code">5602</code>');
    expect(html).toContain('<strong>管理费用</strong>');
    expect(html).toContain('<ul class="ga-md-list">');
    expect(html).toContain('<ol class="ga-md-list is-ordered">');
  });

  it('将 HTML 脚本标签转义为纯文本，防止注入执行', () => {
    const malicious = '异常摘要：<script>alert(1)</script> 和 <img src=x onerror=alert(2)>';
    const html = renderToStaticMarkup(createElement(AssistantMarkdown, { content: malicious }));
    expect(html).not.toContain('<script>');
    expect(html).not.toContain('<img');
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;');
  });
});
