import { useState, type ReactNode } from "react";
import { coloursInStep } from "../shell/HugoFace";

/** Which drawing belongs to which example on the sign-in page. */
export type SketchTopic = "Calendar" | "Files" | "Web";

/** A pencil line: it draws itself when the page opens. */
const L = ({ d, delay = 0, w = 1.9 }: { d: string; delay?: number; w?: number }) => <path d={d} pathLength={1} className="sketch-line" style={{ animationDelay: `${delay}ms` }} strokeWidth={w} />;
/** Colour under the lines, a little out of place as in a quick print. */
const Fill = ({ d, soft = false }: { d: string; soft?: boolean }) => <path d={d} className="sketch-fill" fill={soft ? "var(--p-pale)" : "var(--p-second)"} />;

function Sketch({ width, topic, active, className = "", children }: { width: number; topic?: SketchTopic; active?: string; className?: string; children: ReactNode }) {
  const on = topic !== undefined && topic === active;
  return (
    <div className={`sketch shrink-0 ${on ? "sketch-on" : ""} ${className}`} style={{ width }}>
      <svg viewBox={`0 0 ${width} 116`} width={width} height={116} fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round">
        <g className="sketch-boil">{children}</g>
      </svg>
    </div>
  );
}

/** A street drawn in pencil along the foot of the sign-in page: the things Hugo works with. The
 * lines tremble slightly, as in hand-drawn animation, and the drawings hop when touched. */
export function SketchStreet({ active }: { active: string }) {
  const [inStep] = useState(coloursInStep);
  return (
    <div className="pointer-events-none relative h-[158px] overflow-hidden text-fg select-none" aria-hidden>
      <svg width="0" height="0" className="absolute">
        {[2, 7, 11].map((seed, i) => (
          <filter key={seed} id={`pencil-${i + 1}`} x="-5%" y="-5%" width="110%" height="110%">
            <feTurbulence type="fractalNoise" baseFrequency="0.018" numOctaves="1" seed={seed} />
            <feDisplacementMap in="SourceGraphic" scale="4.5" xChannelSelector="R" yChannelSelector="G" />
          </filter>
        ))}
      </svg>

      <div className="sketch-plane absolute top-0 left-0">
        <svg width="150" height="52" viewBox="0 0 150 52" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M4 40C24 48 40 44 46 34S38 16 32 26 50 46 92 28" strokeDasharray="1 7" stroke="var(--c-accent)" strokeWidth="2.2" />
          <path d="M100 25L146 6 124 42 115 30Z" fill="var(--c-bg)" />
          <path d="M115 30L146 6 119 35 117 44 115 30" fill="var(--p-second)" />
        </svg>
      </div>

      <div className="absolute inset-x-0 bottom-[9px] flex items-end justify-between px-6 sm:px-12 lg:px-[clamp(48px,6vw,104px)]">
        <Sketch width={92}>
          <Fill d="M66 26H83V36H66Z" />
          <L d="M50 114V72M42 114V72" />
          <L d="M18 72V48Q18 34 31 34T44 48V72ZM31 34H70Q82 34 82 48V72H44" delay={150} />
          <L d="M66 50V24H82V34H66" delay={450} />
          <L d="M24 52H38" delay={600} />
        </Sketch>

        <Sketch width={92} topic="Calendar" active={active}>
          <Fill d="M15 34H81V51H15Z" />
          <L d="M12 32H78V110H12ZM12 49H78" delay={200} />
          <L d="M28 25V38M62 25V38" delay={450} />
          <L d="M24 62H28M42 62H46M60 62H64M24 78H28M60 78H64M24 94H28M42 94H46M60 94H64" delay={600} w={2.6} />
          <path className="sketch-ring" d="M54 70C46 64 34 68 34 78S46 91 53 86 58 70 47 67" pathLength={1} stroke="var(--c-accent)" strokeWidth="2.4" />
        </Sketch>

        <Sketch width={176} className="max-sm:hidden">
          <path d="M43 49H121V100H43Z" className="hugo-colours" style={{ animationDelay: inStep }} stroke="none" />
          <L d="M44 44H112Q117 44 117 49V100H39V49Q39 44 44 44Z" delay={250} />
          <L d="M28 100H128L134 110H22Z" delay={450} />
          <g className="sketch-face" stroke="none" fill="#17171b">
            <rect className="hugo-eye" x="66" y="59" width="6.5" height="24" rx="3.2" />
            <rect className="hugo-eye" x="84" y="59" width="6.5" height="24" rx="3.2" />
            <path d="M71 71Q78 78 85 71" fill="none" stroke="#17171b" strokeWidth="4" />
          </g>
          <Fill d="M147 90H166V108H150Z" />
          <L d="M144 86H166V102Q166 110 158 110H152Q144 110 144 102ZM166 90Q174 90 174 96T166 101" delay={650} />
          <path className="sketch-steam" d="M150 78Q146 73 150 68T150 58" strokeWidth="1.7" />
          <path className="sketch-steam" style={{ animationDelay: "-1.4s" }} d="M160 78Q156 73 160 68T160 58" strokeWidth="1.7" />
        </Sketch>

        <Sketch width={84} className="max-xl:hidden">
          <L d="M20 110Q10 84 26 70Q18 54 23 38L32 47Q39 45 46 47L55 38Q60 54 52 70Q68 84 58 110Z" delay={300} />
          <L d="M33 57V60M45 57V60" delay={700} w={2.8} />
          <L d="M36 65Q39 68 42 65M34 110V96M44 110V96" delay={750} />
          <path className="sketch-tail" d="M58 108Q80 108 77 91T82 74" strokeWidth="1.9" />
        </Sketch>

        <Sketch width={104} topic="Files" active={active} className="max-sm:hidden">
          <g className="sketch-paper">
            <Fill d="M29 38H76V84H29Z" soft />
            <L d="M26 35H73V84H26ZM36 46H62M36 55H56" delay={300} />
          </g>
          <path d="M12 110V56H36L44 64H92V110Z" fill="var(--c-bg)" stroke="none" />
          <Fill d="M15 68H95V112H15Z" />
          <L d="M12 110V54H36L44 64H92V110Z" delay={450} />
        </Sketch>

        <Sketch width={56} className="max-xl:hidden">
          <L d="M28 112V66M28 88L40 76M28 80L18 70" delay={500} />
          <L d="M28 72Q8 74 8 56 6 40 18 34 24 18 36 28 52 32 49 48 54 66 28 72Z" delay={350} />
        </Sketch>

        <Sketch width={142} topic="Web" active={active}>
          <g className="sketch-light">
            <Fill d="M28 66H70V92H28Z" soft />
          </g>
          <Fill d="M20 28H42L38 48H10ZM64 28H86V48H62ZM108 28H122L132 48H110Z" />
          <L d="M18 48V110H124V48" delay={400} />
          <L d="M20 26H122L133 47Q126 56 119 47 112 56 105 47 98 56 91 47 84 56 77 47 70 56 63 47 56 56 49 47 42 56 35 47 28 56 21 47 14 56 9 47Z" delay={550} />
          <L d="M26 64H68V90H26ZM47 64V90M84 110V66H108V110" delay={750} />
          <L d="M101 88V91" delay={900} w={2.8} />
        </Sketch>
      </div>

      <svg className="sketch-ground absolute inset-x-0 bottom-0 h-4 w-full" viewBox="0 0 1000 16" preserveAspectRatio="none" fill="none">
        <path d="M0 6C90 3 170 8 260 6S430 3 520 6 700 8 790 5 930 7 1000 5" stroke="var(--c-accent)" strokeWidth="2" vectorEffect="non-scaling-stroke" />
      </svg>
    </div>
  );
}
