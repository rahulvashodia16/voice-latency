// From the project root with Node 22.18+ run node --test client/tests/routes.mjs
import assert from 'node:assert/strict'
import test from 'node:test'
import {callRoute} from '../src/routes.ts'

const routes = {
  assisted: ['Deepgram','OpenAI','ElevenLabs'],
  adaptive: ['Deepgram','OpenAI','ElevenLabs'],
  overlap: ['Deepgram','OpenAI','ElevenLabs'],
  'local-voice': ['Deepgram','OpenAI'],
  openai: ['OpenAI'],
  'raw-rtc': ['OpenAI'],
  hybrid: ['OpenAI'],
  'hybrid-v2': ['OpenAI'],
}

for (const [strategy,expected] of Object.entries(routes)){
  test(`notice matches ${strategy}`,()=>{
    const {mode,policy}=callRoute({paid:true,cloud:true,strategy})
    for(const surface of [mode,policy]){
      assert.deepEqual(['Deepgram','OpenAI','ElevenLabs'].filter(p=>surface.includes(p)),expected)
    }
    assert.match(policy,/notes/)
    assert.match(policy,/headphones/)
    if(strategy.startsWith('hybrid')){
      assert.match(policy,/on this Mac/)
      assert.doesNotMatch(policy,/receives (your )?(audio|speech)/)
      assert.equal(mode.includes('v2'),strategy==='hybrid-v2')
    }
  })
}
test('offline and local can be used without a provider',()=>{
  assert.equal(callRoute({paid:false}).mode,'Replay only')
  assert.equal(callRoute({paid:false,local:true}).mode,'On this Mac')
})
test('an unknown strategy cannot assert a provider list',()=>{
  const {policy}=callRoute({paid:true,cloud:true,strategy:'other'})
  assert.doesNotMatch(policy,/Deepgram|ElevenLabs|OpenAI/)
})
