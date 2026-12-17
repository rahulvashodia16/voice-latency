import {Caller, type Run} from './audio'

const measure = async (options:Run) => {
  const {pcm,meta}=await new Caller().run(options)
  const r=await fetch('/capture',{method:'POST',headers:{
    'Content-Type':'application/octet-stream',
    'X-Experiment':options.endpoint?.room||'calibration'
  },body:pcm})
  if(!r.ok)throw Error('Could not deliver capture')
  return meta
}
if (new URLSearchParams(location.search).has('bench')) Object.assign(window,{measure})
else void import('./app')
