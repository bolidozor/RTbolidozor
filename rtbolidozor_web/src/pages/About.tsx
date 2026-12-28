import { PageHead } from './ui'

export default function About() {
  return (
    <div className="page">
      <PageHead title="About Bolidozor" />
      <div className="prose">
        <p>
          <strong>Bolidozor</strong> is a network dedicated to the detection and analysis of meteors using radio
          signals. The network operates by detecting reflections of signals from the{' '}
          <a href="https://fr.wikipedia.org/wiki/Graves_(radar)">Graves transmitter</a>, which reflect off ionized
          trails left behind by meteors as they enter Earth’s atmosphere.
        </p>
        <p>
          This page provides <strong>real-time data</strong> and visualizations of measurements collected by
          various stations across the network. Each station works autonomously, utilizing GPS for accurate time
          synchronization. Stations use <a href="https://www.openhardware.io/">open-source hardware</a> built with
          the <a href="https://mlab.cz">MLAB kit</a>.
        </p>
        <p>
          Bolidozor’s mission is to monitor meteor activity and serve as a platform for long-term scientific
          research and public education. Through collaborations with academic institutions, we contribute to the
          understanding of meteors and their impact on Earth’s atmosphere. Learn more at{' '}
          <a href="https://bolidozor.cz">bolidozor.cz</a>.
        </p>
      </div>
    </div>
  )
}
