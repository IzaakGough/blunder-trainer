import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Chessboard } from 'react-chessboard'
import { uciSquares, type PuzzleReport, type PuzzleType } from './api/puzzles'
import {
  fetchNextPuzzle,
  fetchPracticePuzzle,
  formatDueIn,
  recordAttempt,
  type Attempt,
  type AttemptMode,
  type SessionProgress,
  type TrainingPuzzle,
} from './api/train'
import { formatLine, formatTimeControl, relativeDate, winPct } from './train/format'
import {
  buildTimeline,
  dropToUci,
  isFinished,
  playMove,
  playReply,
  revealSolution,
  startSolve,
  timeTakenMs,
  toSolvePuzzle,
  type SolveState,
} from './train/solve'
import { ReportPuzzle } from './ReportPuzzle'

const TYPE_LABELS: Record<PuzzleType, string> = {
  blunder: 'Blunder',
  missed_opportunity: 'Missed opportunity',
}
const PLAYED_COLOR = 'rgba(198, 40, 40, 0.8)'
const BEST_COLOR = 'rgba(46, 125, 50, 0.8)'
const LAST_MOVE_STYLE = { background: 'rgba(255, 213, 79, 0.45)' }
/** Pause on the position before the opponent's move, then animate it in. */
export const INTRO_DELAY_MS = 600
/** Pause before the opponent's reply in a multi-move line. */
export const REPLY_DELAY_MS = 500
/** "Show solution" plays the line one move per this many ms. */
export const REVEAL_STEP_MS = 900
const ALSO_GOOD = "Good move, but there's a better one. Try again."

/** The puzzle's verified line (UCI), else the engine PV from the analysis. */
const solutionLine = (p: TrainingPuzzle) => (p.line?.length ? p.line.map((s) => s.uci) : p.best_line)

/** Train: today's spaced-repetition session (due reviews, then new puzzles), or free
 * practice (any trainable puzzle, weak ones more often; the schedule is left alone). */
export function TrainPage() {
  const [mode, setMode] = useState<AttemptMode>('session')
  const [puzzle, setPuzzle] = useState<TrainingPuzzle | null | undefined>(undefined)
  const [progress, setProgress] = useState<SessionProgress | null>(null)
  const [saved, setSaved] = useState<Attempt | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [solve, setSolve] = useState<SolveState | null>(null)
  const [view, setView] = useState(0)
  const [saveError, setSaveError] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [autoplay, setAutoplay] = useState(false)
  const [reported, setReported] = useState<PuzzleReport | null>(null)
  const loadSeq = useRef(0)

  const request = useCallback((mode: AttemptMode, exclude?: number) => {
    const seq = ++loadSeq.current
    ;(mode === 'practice' ? fetchPracticePuzzle : fetchNextPuzzle)(exclude)
      .then((next) => {
        if (seq !== loadSeq.current) return
        setPuzzle(next.puzzle)
        setProgress(next.progress)
        setView(0)
      })
      .catch(() => seq === loadSeq.current && setLoadError(true))
  }, [])

  useEffect(() => {
    request('session')
    const seqRef = loadSeq
    return () => {
      seqRef.current++ // ignore in-flight responses after unmount
    }
  }, [request])

  const finished = solve !== null && isFinished(solve)
  const timeline = useMemo(
    () =>
      puzzle
        ? buildTimeline(
            puzzle.prev_fen,
            puzzle.prev_move_uci,
            puzzle.fen,
            finished ? solutionLine(puzzle) : [],
          )
        : null,
    [puzzle, finished],
  )

  // Show the position before the opponent's move, then play it in and start the clock.
  useEffect(() => {
    if (!puzzle || !timeline || solve) return
    const begin = () => {
      setView(timeline.puzzleIndex)
      setSolve(startSolve(toSolvePuzzle(puzzle), Date.now()))
    }
    if (timeline.puzzleIndex === 0) {
      begin()
      return
    }
    const timer = setTimeout(begin, INTRO_DELAY_MS)
    return () => clearTimeout(timer)
  }, [puzzle, timeline, solve])

  const finish = useCallback(
    (next: SolveState) => {
      setSolve(next)
      setNotice(null)
      if (!puzzle || !timeline || !next.result) return
      setView(timeline.puzzleIndex)
      const id = puzzle.id
      recordAttempt(id, next.result, timeTakenMs(next) ?? 0, {
        hadAlternative: next.hadAlternative,
        mode,
      })
        .then((a) => setSaved((cur) => (a.puzzle_id === id ? a : cur)))
        .catch(() => setSaveError(true))
    },
    [puzzle, timeline, mode],
  )

  // After a correct move in a multi-move line, play the opponent's stored reply.
  useEffect(() => {
    if (!solve?.awaitingReply) return
    const timer = setTimeout(() => {
      const next = playReply(solve, Date.now())
      if (isFinished(next)) finish(next)
      else setSolve(next)
    }, REPLY_DELAY_MS)
    return () => clearTimeout(timer)
  }, [solve, finish])

  // "Show solution": step through the line once (arrow keys take over).
  const lastFrame = timeline ? timeline.frames.length - 1 : 0
  useEffect(() => {
    if (!autoplay || view >= lastFrame) return
    const timer = setTimeout(() => setView((v) => Math.min(lastFrame, v + 1)), REVEAL_STEP_MS)
    return () => clearTimeout(timer)
  }, [autoplay, view, lastFrame])

  const onDrop = (from: string, to: string | null): boolean => {
    if (!solve || finished || solve.awaitingReply || !to || !timeline) return false
    if (view !== timeline.puzzleIndex) return false
    const uci = dropToUci(solve.fen, from, to, solve.puzzle.solution[solve.step])
    const { state, feedback } = playMove(solve, uci, Date.now())
    if (feedback === 'illegal' || feedback === 'ignored') return false
    if (feedback === 'alternative') {
      setSolve(state)
      setNotice(ALSO_GOOD)
      return false // the piece goes back: find the better move
    }
    if (isFinished(state)) finish(state)
    else {
      setSolve(state)
      setNotice('✓ Correct, keep going…')
    }
    return true
  }

  const reveal = () => {
    if (!solve) return
    finish(revealSolution(solve, Date.now()))
    setAutoplay(true)
  }

  /** Load the next puzzle in `nextMode` (switching mode drops the current puzzle). */
  const load = useCallback(
    (nextMode: AttemptMode) => {
      setMode(nextMode)
      setPuzzle(undefined)
      setSolve(null)
      setSaved(null)
      setSaveError(false)
      setLoadError(false)
      setNotice(null)
      setAutoplay(false)
      setReported(null)
      request(nextMode, puzzle?.id ?? undefined)
    },
    [request, puzzle],
  )
  const next = useCallback(() => load(mode), [load, mode])
  const switchMode = () => load(mode === 'practice' ? 'session' : 'practice')

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!timeline) return
      const target = e.target as HTMLElement | null
      const tag = target?.tagName
      if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return
      if (target?.closest?.('.report-puzzle')) return // Enter there picks a report reason
      // Enter is handled here even when the Next button has focus (preventDefault stops the
      // native click, so it loads once): the board's drag library can swallow that click.
      const last = finished ? timeline.frames.length - 1 : timeline.puzzleIndex
      if (e.key === 'ArrowLeft') setView((v) => Math.max(0, v - 1))
      else if (e.key === 'ArrowRight') setView((v) => Math.min(last, v + 1))
      else if (e.key === 'Enter' && finished && tag !== 'A') next()
      else return
      if (e.key !== 'Enter') setAutoplay(false)
      e.preventDefault()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [timeline, finished, next])

  if (loadError) return <p className="error">Could not load a puzzle.</p>
  if (puzzle === undefined) return <p>Loading…</p>
  if (puzzle === null) {
    if (!progress?.puzzles_total && !progress?.learned) {
      return <p>No puzzles yet: import and analyse some games first.</p>
    }
    if (mode === 'practice') {
      return (
        <section className="train session-done" aria-label="Train">
          <p>Nothing to practise: every puzzle is learned.</p>
          <button type="button" onClick={switchMode}>
            Back to daily session
          </button>
        </section>
      )
    }
    return <SessionDone progress={progress} onPractice={switchMode} />
  }
  if (!timeline) return null

  const atPuzzle = view === timeline.puzzleIndex
  const frame = timeline.frames[Math.min(view, timeline.frames.length - 1)]
  const position = solve && !finished && atPuzzle ? solve.fen : frame.fen
  const lastMove =
    solve && !finished && atPuzzle && solve.moves.length
      ? solve.moves[solve.moves.length - 1]
      : frame.lastMove
  const squareStyles: Record<string, React.CSSProperties> = {}
  if (lastMove) for (const sq of uciSquares(lastMove)) squareStyles[sq] = LAST_MOVE_STYLE
  const arrows =
    finished && atPuzzle
      ? [arrow(puzzle.played_move_uci, PLAYED_COLOR), arrow(puzzle.best_move_uci, BEST_COLOR)]
      : []

  return (
    <section className="train" aria-label="Train">
      <div className="train-header">
        {progress && <ProgressLine progress={progress} mode={mode} />}
        <button type="button" className="mode-toggle" onClick={switchMode}>
          {mode === 'practice' ? 'Back to daily session' : 'Free practice'}
        </button>
      </div>
      <p className="caption">
        vs. {puzzle.opponent_name} · {formatTimeControl(puzzle.time_control)} ·{' '}
        {relativeDate(puzzle.played_at)}
      </p>
      <div className="train-board">
        <Chessboard
          options={{
            id: 'train',
            position,
            boardOrientation: puzzle.my_color,
            allowDragging: Boolean(solve && !finished && !solve.awaitingReply && atPuzzle),
            arrows,
            squareStyles,
            onPieceDrop: ({ sourceSquare, targetSquare }) => onDrop(sourceSquare, targetSquare),
          }}
        />
      </div>
      {!finished && (
        <div className="toolbar">
          <span>{solve ? `Your move (${puzzle.my_color})` : 'Get ready…'}</span>
          <button type="button" disabled={!solve} onClick={reveal}>
            Show solution
          </button>
          {/* Reporting while solving skips the puzzle: no attempt, schedule untouched. */}
          <ReportPuzzle key={puzzle.id} puzzleId={puzzle.id} onReported={next} />
        </div>
      )}
      {!finished && notice && (
        <p className="notice" role="status">
          {notice}
        </p>
      )}
      {finished && solve && (
        <RevealPanel
          puzzle={puzzle}
          solve={solve}
          saved={saved}
          reported={reported}
          onReported={setReported}
          onNext={next}
        />
      )}
      {saveError && <p className="error">Could not save this attempt.</p>}
      <p className="muted hint">← → step through moves{finished ? ' · Enter: next puzzle' : ''}</p>
    </section>
  )
}

function arrow(uci: string, color: string) {
  const [startSquare, endSquare] = uciSquares(uci)
  return { startSquare, endSquare, color }
}

const RESULT_TEXT = {
  correct: '✓ Correct!',
  failed: '✗ Not the best move.',
  revealed: 'Solution shown.',
} as const

/** "Reviews 3/8 · New 2/10 · Learned 5", or "Free practice · … · Learned 5" */
function ProgressLine({ progress: p, mode }: { progress: SessionProgress; mode: AttemptMode }) {
  return (
    <p className="session-progress" aria-label="Session progress">
      {mode === 'practice'
        ? "Free practice (doesn't change your schedule)"
        : `Reviews ${p.reviews_done}/${p.reviews_total} · New ${p.new_done}/${p.new_total}`}{' '}
      · Learned {p.learned}
    </p>
  )
}

function SessionDone({
  progress: p,
  onPractice,
}: {
  progress: SessionProgress
  onPractice: () => void
}) {
  const reviews = p.reviews_done + p.new_done
  return (
    <section className="train session-done" aria-label="Train">
      <h2>Today's session is done</h2>
      <p>
        {reviews === 0
          ? 'Nothing due today.'
          : `You trained ${reviews} puzzle${reviews === 1 ? '' : 's'} today.`}{' '}
        Tomorrow: {p.due_tomorrow} review{p.due_tomorrow === 1 ? '' : 's'} due
        {p.new_per_day > 0 ? ` + up to ${p.new_per_day} new` : ''}.
      </p>
      <p aria-label="Learned">
        Learned: {p.learned} puzzle{p.learned === 1 ? '' : 's'} (retired from reviews).
      </p>
      <p>
        <button type="button" onClick={onPractice} autoFocus>
          Free practice
        </button>{' '}
        <span className="muted">Keep solving; it won't change your schedule.</span>
      </p>
    </section>
  )
}

/** "You've missed this N times" with a link to each game at that move (most recent first). */
function MissHistory({ puzzle: p }: { puzzle: TrainingPuzzle }) {
  return (
    <div className="misses" aria-label="Missed in games">
      <p>
        <strong>You've missed this {p.miss_count} times</strong>
      </p>
      <ul>
        {p.occurrences.map((o) => (
          <li key={`${o.game_id}-${o.ply}`}>
            <a href={o.lichess_url}>
              {relativeDate(o.played_at)} vs. {o.opponent_name}
            </a>
            : {o.played_move_san}?{o.caused_lapse ? ' (after training it)' : ''}
          </li>
        ))}
      </ul>
    </div>
  )
}

function RevealPanel({
  puzzle: p,
  solve,
  saved,
  reported,
  onReported,
  onNext,
}: {
  puzzle: TrainingPuzzle
  solve: SolveState
  saved: Attempt | null
  reported: PuzzleReport | null
  onReported: (report: PuzzleReport) => void
  onNext: () => void
}) {
  const result = solve.result ?? 'revealed'
  return (
    <div className="reveal" data-result={result} aria-label="Solution">
      <p className="result">{RESULT_TEXT[result]}</p>
      <p>
        Best was <strong>{p.best_move_san}</strong> (win% {winPct(p.win_before)} →{' '}
        {winPct(p.win_after_best)})
      </p>
      {p.line && p.line.length > 1 && (
        <p>
          Line: <strong>{formatLine(p.fen, p.line.map((s) => s.san))}</strong>
        </p>
      )}
      <p>
        In {p.miss_count > 1 ? 'your latest game' : 'the game'} you played{' '}
        <strong>{p.played_move_san}?</strong> (win% {winPct(p.win_before)} →{' '}
        {winPct(p.win_after_played)})
      </p>
      <p>
        <span className="type" data-type={p.type}>
          {TYPE_LABELS[p.type]}
        </span>{' '}
        · <a href={p.lichess_url}>View move on Lichess</a>
      </p>
      {p.miss_count > 1 && <MissHistory puzzle={p} />}
      {saved && !reported && saved.mode === 'practice' && (
        <p className="next-due">Practice: schedule unchanged</p>
      )}
      {saved && !reported && saved.mode !== 'practice' && saved.next_due && (
        <p className="next-due">See again {formatDueIn(saved.next_due)}</p>
      )}
      <button type="button" onClick={onNext} autoFocus>
        Next puzzle
      </button>{' '}
      {reported ? (
        <p className="reported">Reported: hidden from training (restore it on /review).</p>
      ) : (
        <ReportPuzzle key={p.id} puzzleId={p.id} onReported={onReported} />
      )}
    </div>
  )
}
