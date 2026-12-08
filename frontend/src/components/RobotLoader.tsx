/* The little robot that bounces while YesBoss is thinking (Let's Talk). Two copies of one animated SVG: light lines for the
   dark theme, dark lines for the light theme. globals.css shows the right one. Plain images, so no script runs and the
   animation costs nothing to load. */
export default function RobotLoader({ size = 56 }: { size?: number }) {
  const style = { height: size, width: Math.round((size * 680) / 940) };
  return (
    <span className="robot-loader" role="img" aria-label="Thinking" style={style}>
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img className="robot-loader__dark" src="/loaders/robot-dark.svg" alt="" width={style.width} height={style.height} />
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img className="robot-loader__light" src="/loaders/robot-light.svg" alt="" width={style.width} height={style.height} />
    </span>
  );
}
