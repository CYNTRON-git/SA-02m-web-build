#!/usr/bin/env node
// comment-mutation-proof-exempt: drives the shipped MQTT form and its listeners.
import assert from 'node:assert/strict';
import { loadMqttJs, El } from './mqtt-js-sandbox.mjs';

function fixture(extra, lang = 'ru') {
  const s = loadMqttJs({lang});
  const dev = {id: 'ce02m3-COM2-14', type: 'ce02m3', ...extra};
  const initial = JSON.stringify(dev);
  const container = new El('div');
  Object.assign(s.ctx, {dev, container, CSS: {escape: String}});
  s.run('_config.devices = [dev]; buildCE02M3Channels(dev, container)');
  assert.equal(JSON.stringify(dev), initial, 'Opening a meter must not rewrite YAML');
  const toggle = key => container.all().find(el => el.attrs['data-ce-channel'] === key);
  const click = (key, checked) => {
    const el = toggle(key);
    assert.ok(el && !el.disabled, key);
    el.checked = checked;
    el.dispatch('change');
  };
  return {container, dev, toggle, click, count: () => s.run('countChannelsEnabled(dev)'),
    total: s.run('countChannelsTotal(dev)'), polls: () => s.run('countPollEnabled(dev)')};
}

const m = fixture({});
assert.equal(m.total, 36);
assert.equal(m.count(), 29);
assert.equal(m.polls(), 32);
assert.equal(m.toggle('apparent_c').checked, false);
assert.equal(m.toggle('energy_active_import_c').checked, false);
assert.equal(m.toggle('energy_reactive_export').checked, true);
assert.equal(m.toggle('asic_temp').disabled, true);
m.click('apparent_a', true);
assert.deepEqual({...m.dev.channels_enabled}, {power_apparent: true});
assert.equal(m.toggle('apparent_total').checked, true);
assert.equal(m.count(), 33);
m.click('energy_active_import_a', true);
assert.equal(m.dev.publish_per_phase_energy, true);
assert.equal(m.toggle('energy_active_import_c').checked, true);
assert.equal(m.count(), 36);
m.click('energy_reactive_export', false);
assert.equal(m.dev.channels_enabled.energy, false);
assert.equal(m.toggle('energy_active_import').checked, false);
assert.equal(m.toggle('energy_active_import_a').disabled, true);
assert.equal(m.count(), 28);
m.click('energy_apparent', true);
assert.equal(m.toggle('energy_active_import_c').checked, true);
m.click('voltage_a', false);
assert.equal(m.toggle('voltage_bc').checked, false);
assert.equal(m.toggle('voltage_bc').disabled, true);
assert.equal(m.count(), 30);
m.click('voltage_c', true);
m.click('voltage_ab', false);
assert.equal(m.toggle('voltage_bc').checked, false);
assert.equal(m.toggle('voltage_a').checked, true);
assert.equal(m.count(), 33);
const one = fixture({phases: ['B'], channels_enabled: {line_voltages: false}}, 'en');
assert.equal(one.count(), 22);
assert.equal(one.toggle('power_c').disabled, true);
assert.equal(one.toggle('power_b').checked, true);
assert.ok(one.container.textContent.includes('Reactive energy export'));
assert.ok(one.container.textContent.includes('Apparent power'));
console.log('PASS CE measurements, optional groups, phase filtering and synchronized toggles');
