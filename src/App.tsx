import { useRef, useState } from 'react'

const tools = [
  { id: 'pdf-to-word', label: 'PDF to Word', desc: 'Turn PDFs into editable documents.', icon: '↗', color: 'bg-violet-100 text-violet-800' },
  { id: 'word-to-pdf', label: 'Word to PDF', desc: 'Share Word files as polished PDFs.', icon: '⇄', color: 'bg-blue-100 text-blue-800' },
  { id: 'reduce', label: 'Reduce size', desc: 'Make your documents easier to share.', icon: '↘', color: 'bg-teal-100 text-teal-800' },
]
const api = import.meta.env.VITE_QUICKFLIP_API_URL?.replace(/\/$/, '')
const primary = 'inline-flex min-h-11 items-center justify-center rounded-xl bg-indigo-700 px-5 font-semibold text-white hover:bg-indigo-800 disabled:cursor-not-allowed disabled:bg-slate-500'
const field = 'min-h-11 rounded-lg border border-slate-400 bg-transparent px-3'

export default function App() {
  const [dark, setDark] = useState(false)
  const [tool, setTool] = useState(0)
  const [step, setStep] = useState(0)
  const [files, setFiles] = useState<File[]>([])
  const [error, setError] = useState('')
  const [progress, setProgress] = useState(0)
  const [message, setMessage] = useState('')
  const [download, setDownload] = useState('')
  const [busy, setBusy] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const active = useRef<{ controller: AbortController; id?: string } | null>(null)
  const selected = tools[tool]

  function add(items: FileList | null) {
    if (!items?.length) return
    const next = [...files, ...Array.from(items)]
    if (next.length > 8 || next.reduce((sum, f) => sum + f.size, 0) > 50 * 1024 ** 2 || next.some(f => !/\.(pdf|docx)$/i.test(f.name))) {
      setError('Choose up to eight PDF or DOCX files, with a combined size of 50 MB or less.')
      return
    }
    setError('')
    setFiles(next)
    setTool(next.every(f => /\.pdf$/i.test(f.name)) ? (tool === 2 ? 2 : 0) : next.every(f => /\.docx$/i.test(f.name)) ? (tool === 2 ? 2 : 1) : 2)
    setStep(1)
  }

  function cancel() {
    const run = active.current
    if (!run) return
    active.current = null
    run.controller.abort()
    if (run.id) void fetch(`${api}/jobs/${run.id}`, { method: 'DELETE' }).catch(() => {})
    setBusy(false)
    setMessage('Conversion cancelled.')
  }

  async function convert(form: FormData) {
    if (!api) { setError('Live conversion is not connected in this preview. Configure VITE_QUICKFLIP_API_URL to enable it.'); return }
    const run: NonNullable<typeof active.current> = { controller: new AbortController() }
    active.current = run
    setStep(3); setBusy(true); setError(''); setProgress(0); setDownload(''); setMessage('Uploading files…')
    async function request(path: string, options?: RequestInit) {
      const response = await fetch(`${api}${path}`, { ...options, signal: run.controller.signal })
      const data = await response.json()
      if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Check your options and try again.')
      return data
    }
    try {
      const upload = new FormData()
      files.forEach(f => upload.append('files', f))
      const { upload_id } = await request('/upload', { method: 'POST', body: upload })
      const { id } = await request('/jobs', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
        upload_id, tool: selected.id, ocr: form.has('ocr'), paper: form.get('paper') ?? 'A4',
        orientation: form.get('orientation') ?? 'portrait', password: form.get('password') || null,
        level: form.get('level') ?? 'medium',
      }) })
      run.id = id
      while (!run.controller.signal.aborted) {
        const job = await request(`/jobs/${id}`)
        setProgress(job.progress)
        if (job.status === 'complete') {
          setDownload(`${api}${job.download_url}`)
          setMessage(job.percentage_saved > 0 ? `Ready to download · ${job.percentage_saved}% smaller` : 'Your files are ready to download.')
          break
        }
        if (job.status === 'failed' || job.status === 'cancelled') throw new Error(job.error || 'Conversion cancelled.')
        setMessage(job.status === 'queued' ? 'Waiting in the queue…' : 'Converting your files…')
        await new Promise(resolve => setTimeout(resolve, 2000))
      }
    } catch (reason) {
      if (!run.controller.signal.aborted) { setMessage(''); setError(reason instanceof Error ? reason.message : 'Something went wrong. Please try again.') }
    } finally {
      if (active.current === run) { active.current = null; setBusy(false) }
    }
  }

  const card = dark ? 'border-slate-700 bg-slate-900' : 'border-slate-200 bg-white'
  const muted = dark ? 'text-slate-300' : 'text-slate-600'
  return (
    <div className={`min-h-screen ${dark ? 'bg-slate-950 text-white' : 'bg-[#f8f9ff] text-slate-950'}`}>
      <header className={`border-b ${card}`}>
        <div className="mx-auto flex max-w-6xl items-center justify-between px-5 py-3 sm:px-8">
          <a href="#" className="flex min-h-11 items-center gap-2 text-xl font-extrabold tracking-tight"><span className="grid size-9 place-items-center rounded-xl bg-indigo-700 text-white" aria-hidden="true">⇄</span>QuickFlip</a>
          <nav aria-label="Main navigation" className="flex items-center gap-4 text-sm font-semibold sm:gap-7">
            <a className="hidden min-h-11 items-center sm:inline-flex" href="#how">How it works</a>
            <a className="inline-flex min-h-11 items-center" href="#faq">FAQ</a>
            <button className={`size-11 rounded-xl border ${card}`} aria-label="Dark mode" aria-pressed={dark} onClick={() => setDark(!dark)}>{dark ? '☀' : '☾'}</button>
          </nav>
        </div>
      </header>
      <main>
        <section className={`px-5 pb-20 pt-12 text-center sm:pt-16 ${dark ? 'bg-gradient-to-b from-indigo-950 to-slate-950' : 'bg-gradient-to-b from-[#ecebff] to-[#f8f9ff]'}`}>
          <span className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-sm font-semibold ${dark ? 'border-indigo-400 text-indigo-200' : 'border-indigo-200 bg-white text-indigo-800'}`}><span aria-hidden="true">✦</span> YOUR EVERYDAY FILE TOOLKIT</span>
          <h1 className="mx-auto mt-5 max-w-4xl text-4xl font-extrabold leading-tight tracking-tight sm:text-6xl">Flip files. <span className={dark ? 'text-indigo-300' : 'text-indigo-700'}>Skip the hassle.</span></h1>
          <p className={`mx-auto mt-4 max-w-xl text-base sm:text-lg ${muted}`}>Convert and compress PDFs and Word documents in seconds. Simple tools, no account needed.</p>
        </section>
        <section aria-label="File converter" className={`relative mx-auto -mt-10 w-[calc(100%-2rem)] max-w-5xl rounded-3xl border p-4 shadow-xl shadow-indigo-950/5 sm:p-7 ${card}`}>
          <ol aria-label="Conversion steps" className={`mb-6 grid grid-cols-4 gap-1 border-b pb-5 text-center text-sm font-semibold ${dark ? 'border-slate-700' : 'border-slate-200'}`}>
            {['Choose tool', 'Upload', 'Options', 'Download'].map((label, i) => <li key={label} aria-current={i === step ? 'step' : undefined} className={`flex flex-col items-center gap-2 sm:flex-row sm:justify-center ${i === step ? dark ? 'text-indigo-200' : 'text-indigo-800' : muted}`}><span className={`grid size-7 place-items-center rounded-full ${i === step ? 'bg-indigo-700 text-white' : dark ? 'bg-slate-800' : 'bg-slate-100'}`}>{i + 1}</span>{label}</li>)}
          </ol>
          {step < 2 && <>
            <h2 className="text-xl font-bold">Choose a tool</h2>
            <div className="mt-3 grid gap-3 sm:grid-cols-3">
              {tools.map((item, i) => <button key={item.id} aria-pressed={tool === i} onClick={() => { setTool(i); setStep(files.length ? 1 : 0); setError('') }} className={`flex items-center gap-3 rounded-2xl border p-3 text-left hover:border-indigo-500 sm:items-start sm:p-4 ${tool === i ? dark ? 'border-indigo-400 bg-indigo-950' : 'border-indigo-600 bg-indigo-50' : card}`}>
                <span className={`grid size-10 shrink-0 place-items-center rounded-xl text-xl ${item.color}`} aria-hidden="true">{item.icon}</span><span><strong className="block">{item.label}</strong><span className={`block text-sm ${muted}`}>{item.desc}</span></span>
              </button>)}
            </div>
            <div onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); add(event.dataTransfer.files) }} className={`mt-5 rounded-2xl border-2 border-dashed p-6 text-center ${dark ? 'border-indigo-400 bg-slate-950' : 'border-indigo-300 bg-[#fafaff]'}`}>
              <span className="mx-auto mb-2 grid size-11 place-items-center rounded-xl bg-indigo-100 text-indigo-800" aria-hidden="true"><svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M12 16V4m-4 4 4-4 4 4M4 15v5h16v-5"/></svg></span>
              <h3 className="text-lg font-bold">Drag and drop your files here</h3>
              <p className={`mb-4 mt-1 text-sm ${muted}`}>PDF or DOCX · Up to 50 MB total</p>
              <button className={primary} onClick={() => input.current?.click()}>Browse files</button>
              <input ref={input} type="file" multiple accept=".pdf,.docx" className="sr-only" tabIndex={-1} aria-label="Browse files" onChange={e => { add(e.currentTarget.files); e.currentTarget.value = '' }} />
            </div>
            {files.length > 0 && <><ul className="mt-3">{files.map((file, i) => <li key={`${file.name}-${i}`} className="flex items-center justify-between gap-3 text-sm"><span className="min-w-0 break-all">{file.name} · {Math.ceil(file.size / 1024)} KB</span><button className="min-h-11 px-3 underline" aria-label={`Remove ${file.name}`} onClick={() => setFiles(files.filter((_, n) => n !== i))}>Remove</button></li>)}</ul><button className={`${primary} mt-3`} onClick={() => { if (files.some(f => selected.id === 'pdf-to-word' ? !/\.pdf$/i.test(f.name) : selected.id === 'word-to-pdf' && !/\.docx$/i.test(f.name))) { setError('Choose the matching tool or use Reduce size for mixed files.'); return }; setError(''); setStep(2) }}>Continue to options</button></>}
          </>}
          {step === 2 && <form className="grid gap-4" onSubmit={event => { event.preventDefault(); void convert(new FormData(event.currentTarget)) }}>
            <h2 className="text-xl font-bold">{selected.label} options</h2>
            {tool === 0 && <label className="flex min-h-11 items-center gap-3"><input type="checkbox" name="ocr" /> Read scanned pages with English OCR</label>}
            {tool === 1 && <div className="grid gap-4 sm:grid-cols-3"><label className="grid gap-1">Paper size<select name="paper" className={field}><option>A4</option><option>Letter</option></select></label><label className="grid gap-1">Orientation<select name="orientation" className={field}><option value="portrait">Portrait</option><option value="landscape">Landscape</option></select></label><label className="grid gap-1">Password (optional)<input name="password" type="password" maxLength={64} className={field} /></label></div>}
            {tool === 2 && <label className="grid max-w-xs gap-1">Compression level<select name="level" defaultValue="medium" className={field}><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></label>}
            <div className="flex gap-3"><button type="button" className="min-h-11 px-4 underline" onClick={() => { setError(''); setStep(1) }}>Back</button><button className={primary}>Convert files</button></div>
          </form>}
          {step === 3 && <div className="grid gap-4"><h2 className="text-xl font-bold">Conversion result</h2><p role="status">{message}</p><progress className="w-full accent-indigo-700" aria-label="Conversion progress" max={100} value={progress} /><div className="flex flex-wrap gap-3">{busy ? <button className={primary} onClick={cancel}>Cancel</button> : <><button className="min-h-11 px-3 underline" onClick={() => { setFiles([]); setStep(0); setError('') }}>Convert another</button>{download && <a className={primary} href={download}>Download</a>}</>}</div></div>}
          {error && <p role="alert" className={`mt-4 rounded-xl p-3 text-sm font-medium ${dark ? 'bg-red-950 text-red-100' : 'bg-red-50 text-red-800'}`}>{error}</p>}
        </section>
        <div className={`mx-auto mt-5 flex max-w-5xl flex-wrap justify-center gap-x-6 gap-y-2 px-5 text-sm font-medium ${muted}`}><span>✓ No signup</span><span>✓ PDF & Word</span><span>✓ Files expire after one hour on the conversion server</span></div>
        <section id="how" className="mx-auto max-w-5xl px-5 pt-14"><h2 className="text-2xl font-bold">How it works</h2><div className="mt-4 grid gap-3 sm:grid-cols-3">{['Choose a tool and add your files.', 'Set your options and start conversion.', 'Download your converted files.'].map((text, i) => <p key={text} className={`rounded-xl border p-4 ${card}`}><strong className="mr-2">{i + 1}.</strong>{text}</p>)}</div></section>
        <section id="faq" className="mx-auto max-w-5xl px-5 py-12"><h2 className="mb-4 text-2xl font-bold">Frequently asked questions</h2>{[['Do I need an account?', 'No. You can use QuickFlip without creating an account.'], ['What files can I upload?', 'Upload PDF and DOCX files, up to eight at a time and 50 MB total.'], ['What happens to my files?', 'Files sent to the conversion server expire after one hour and are removed by scheduled cleanup.']].map(([q, a]) => <details key={q} className={`mb-2 rounded-xl border px-4 ${card}`}><summary className="min-h-11 cursor-pointer py-3 font-semibold">{q}</summary><p className={`pb-4 ${muted}`}>{a}</p></details>)}</section>
      </main>
      <footer className={`border-t p-5 text-center text-sm ${card} ${muted}`}>QuickFlip · Simple document tools</footer>
    </div>
  )
}
