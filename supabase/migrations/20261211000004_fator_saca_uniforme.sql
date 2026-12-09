-- Fator do Breakeven igual ao do MTM: 22,0462 × 1,04 ÷ 20 (R$/saca de 50 kg). Antes: 1,12045 (saca de 50,802 kg, sem os 4%).
update public.admin_config set value = '1.1464024',
  description = 'Fator de conversão cents/lb → R$/saca de 50 kg (22,0462 × 1,04 ÷ 20, o mesmo do MTM)'
, updated_at = current_date
where key = 'breakeven_fator_conversao';
