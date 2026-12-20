// The mode and privacy text must describe the same call, including lab-only routes.
type RouteSettings={paid:boolean,cloud?:boolean,local?:boolean,strategy?:string}

export function callRoute({paid,cloud,local,strategy}:RouteSettings){
  const live=(mode:string,description:string)=>({
    mode, policy:`Use headphones. ${description} Save your recording before another call.`
  })
  if(local) return live('On this Mac','Calls stay on this Mac.')
  if(!cloud){
    if(paid) return live('Live enabled','Audio, text and any call notes go to paid providers.')
    return {mode:'Replay only',policy:'Start the server with --local or --paid to enable calls. Saved trials need no keys.'}
  }
  switch(strategy){
    case 'hybrid':
    case 'hybrid-v2':
      return live(strategy==='hybrid-v2'?'Local speech v2 · OpenAI':'Local speech · OpenAI',
        'Recognition and AI voice run on this Mac. OpenAI receives transcripts and notes for paid text generation.')
    case 'raw-rtc':
    case 'openai':
      return live(strategy==='raw-rtc'?'OpenAI · Direct voice':'OpenAI only · Comparison',
        'OpenAI processes your audio, transcripts and notes and generates the AI voice.')
    case 'local-voice':
      return live('Deepgram · OpenAI · Local voice',
        'Deepgram receives your audio. OpenAI receives transcripts and notes. The AI voice runs on this Mac.')
    case 'assisted':
    case 'adaptive':
    case 'text':
    case 'final':
    case 'overlap': {
      const preview=strategy==='assisted'
      const prefix=preview?'Local preview · ':strategy==='adaptive'?'Adaptive · ':''
      const message=preview?'A local recognizer helps start drafts. ':''
      return live(prefix+'Deepgram · OpenAI · ElevenLabs',message+
        'Deepgram receives your audio. OpenAI receives transcripts and notes. ElevenLabs voices draft replies. High eagerness can interrupt a pause.')
    }
    default:
      return live('Cloud call','Check the selected providers before starting. Calls may send audio, text and notes to paid services.')
  }
}
