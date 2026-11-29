(() => {
const form = document.getElementById('courier-booking-form');
if (!form) return;
const byId = id => document.getElementById(id);
const numeric = (id, fallback=0) => Number(byId(id)?.value || fallback);
const money = value => new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR'}).format(value);
const bookingKey = 'book_' + (crypto.randomUUID ? crypto.randomUUID() : Date.now());
let quoteSequence = 0, quoteTimer;
const payload = () => ({origin_hub_id:numeric('b-orig'), dest_hub_id:numeric('b-dest'),
 service_type:byId('b-svc').value, weight_kg:numeric('b-wt'), length_cm:numeric('b-length',20),
 width_cm:numeric('b-width',15),height_cm:numeric('b-height',10), pieces:numeric('b-pieces',1),
 is_cod:form.elements.payment_mode.value === 'cod',cod_amount:form.elements.payment_mode.value==='cod'?numeric('b-cod'):0});
function summary() {
 for (const [input,output,empty] of [['b-orig','summary-origin','Choose pickup hub'],['b-dest','summary-destination','Choose delivery hub']]) {
  const select=byId(input);byId(output).textContent=select.value ? select.selectedOptions[0].textContent : empty;
 }
 byId('summary-service').textContent=byId('b-svc').selectedOptions[0].textContent;
 const cod=form.elements.payment_mode.value==='cod';byId('cod-field').hidden=!cod;byId('b-cod').required=cod;
 byId('b-cod').min=cod?'0.01':'0';
}
window.calcQuote = async function() {
 summary(); const data=payload(), sequence=++quoteSequence;
 byId('summary-price').textContent='—';byId('summary-weight').textContent='—';byId('summary-eta').textContent='—';
 if(!data.origin_hub_id || !data.dest_hub_id || data.weight_kg<=0) {
  byId('quote-box').textContent='Choose a route and enter weight to see your estimate.';return;
 }
 byId('quote-box').textContent='Calculating your freight estimate…';
 try {
  const quote=await window.apiJson('/api/v1/shipments/quote',{method:'POST',body:JSON.stringify(data)});
  if(sequence!==quoteSequence)return;
  byId('summary-price').textContent=money(quote.quoted_price);
  byId('summary-weight').textContent=quote.chargeable_weight_kg+' kg';
  byId('summary-eta').textContent=quote.eta_hours+' hours';
  byId('quote-box').textContent='Estimate only. Final invoice reflects applicable taxes.';
 } catch(error) {if(sequence===quoteSequence)byId('quote-box').textContent='Estimate unavailable. '+error.message;}
};
form.addEventListener('input',()=>{summary();clearTimeout(quoteTimer);quoteTimer=setTimeout(window.calcQuote,350);});
form.addEventListener('change',()=>{summary();clearTimeout(quoteTimer);window.calcQuote();});
window.submitBooking = async function() {
 if(!form.reportValidity())return;
 const button=byId('create-booking'), error=byId('book-err');
 button.disabled=true;button.textContent='Booking your shipment…';error.hidden=true;
 try {
  const data={...payload(), sender_name:byId('b-sname').value.trim(),sender_phone:byId('b-sphone').value.trim(),
   sender_address:byId('b-saddr').value.trim(),receiver_name:byId('b-rname').value.trim(),receiver_phone:byId('b-rphone').value.trim(),
   receiver_address:byId('b-raddr').value.trim(),declared_value:numeric('b-val'),cargo_description:byId('b-cargo').value.trim()||'Parcel',idempotency_key:bookingKey};
  const booking=await window.apiJson('/api/v1/shipments',{method:'POST',body:JSON.stringify(data)});
  byId('res-wb').textContent=booking.waybill_number;byId('workspace-shipment').href=booking.workspace_url;
  byId('res-link').href=booking.scan_url;byId('res-link').textContent='Open tracking link ↗';
  const prefix='/api/v1/shipments/'+encodeURIComponent(booking.opaque_token);
  byId('res-qr').src=prefix+'/qr.svg';byId('res-c128').src=prefix+'/barcode.svg';
  byId('btn-pdf').href=prefix+'/label?fmt=pdf';byId('btn-rec').href=prefix+'/receipt?paper=A4';byId('btn-rec-main').href=prefix+'/receipt?paper=A4';
  byId('btn-zpl').href=prefix+'/label?fmt=zpl';byId('btn-tspl').href=prefix+'/label?fmt=tspl';
  form.hidden=true;byId('booked-result').hidden=false;byId('booked-result').focus();byId('booked-result').scrollIntoView({behavior:'smooth',block:'start'});
 } catch(err) {error.textContent=err.message;error.hidden=false;error.focus();}
 finally {button.disabled=false;button.textContent='Book courier shipment →';}
};
window.calcQuote();
})();
