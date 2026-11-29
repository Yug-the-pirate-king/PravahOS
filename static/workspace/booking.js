(() => {
const form=document.getElementById('freight-booking-form');if(!form)return;
function update(){
 for(const name of ['origin','destination','weight','eta','currency','mode']){
  const input=form.elements[name],target=document.getElementById('freight-'+name);if(!input||!target)continue;
  let value=input.value;
  if(name==='mode')value=input.value?input.selectedOptions[0].textContent:'Freight';
  if(name==='eta'&&value)value=new Date(value+'T12:00:00').toLocaleDateString(undefined,{day:'numeric',month:'short',year:'numeric'});
  if(name==='weight'&&value)value+=' kg';
  target.textContent=value||({origin:'Add an origin',destination:'Add a destination'}[name]||'—');
 }
}
form.addEventListener('input',update);form.addEventListener('change',update);update();
})();
