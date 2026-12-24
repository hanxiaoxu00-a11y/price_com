// node tests/test_series.cjs
const assert = require('node:assert/strict');
const html = require('node:fs').readFileSync(require('node:path').join(__dirname, '../pricecom/templates/dashboard.html'), 'utf8');
const source = html.slice(html.indexOf('var vendorAliases'), html.indexOf('function chooseSeries'));
const state = {api: {vendor:'DeepSeek', station:'all', mainstream:true, search:''}};
const models = [];
function add(vendor, ids) {
  ids.forEach((model_id, i) => models.push({vendor, model_id, mainstream:true, station_id:String(i % 2)}));
}
add('DeepSeek', ['deepseek-flash', 'deepseek-v4-flash', 'deepseek-v4.1-flash-1017', 'deepseek-v4.1-flash-nothink', 'deepseek-v4-pro']);
add('Anthropic', ['claude-opus-5', 'claude-opus-5-5-max-line', 'claude-opus-5.5-20260101-thinking', 'claude-sonnet-5-5']);
add('OpenAI', ['gpt-6.2-sol', 'gpt-6.2-astra', 'gpt-6.2-mini']);
const picker = Function('DATA','state','sortApiRows','$', source +
  ';return {rows:filteredApiRows, options:()=>seriesOptions, name:seriesName}')(
    {api_models:models}, state, () => 0, () => ({}));
assert.equal(picker.rows().length, 5);
assert.equal(picker.options().length, 5);
state.api.search = 'v41';
assert.equal(picker.rows().length, 2);
state.api.vendor = 'Anthropic';
state.api.search = 'opus55';
assert.equal(picker.rows().length, 2);
state.api.search = '';
picker.rows();
state.api.series = picker.options().find(o => o.label === 'Opus 5').key;
assert.deepEqual(picker.rows().map(m => m.model_id), ['claude-opus-5']);
state.api.station = '1';
assert.equal(picker.rows().length, 2);
assert.equal(state.api.series, '');
Object.assign(state.api, {vendor:'OpenAI', station:'all', search:'gpt62'});
assert.equal(picker.rows().length, 3);
assert.equal(picker.options().length, 3);
assert.equal(picker.name('gemini-3.1-pro-preview'), 'Gemini 3.1 Pro');
assert.equal(picker.name('claude-sonnet-5-5'), 'Sonnet 5.5');
assert.notEqual(picker.name('gpt-oss-20b'), picker.name('gpt-oss-120b'));
