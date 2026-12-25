import { Routes, Route } from 'react-router-dom'
import Layout from './components/Layout'
import Dashboard from './pages/Dashboard'
import MapPage from './pages/MapPage'
import AOIAnalysis from './pages/AOIAnalysis'
import Satellite from './pages/Satellite'
import Landcover from './pages/Landcover'
import ChangeDetection from './pages/ChangeDetection'
import Parcels from './pages/Parcels'
import Encroachment from './pages/Encroachment'
import Review from './pages/Review'
import Reports from './pages/Reports'
import ModelPerformance from './pages/ModelPerformance'
import DataSources from './pages/DataSources'
import Settings from './pages/Settings'
import NotFound from './pages/NotFound'

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="map" element={<MapPage />} />
        <Route path="aoi-analysis" element={<AOIAnalysis />} />
        <Route path="satellite" element={<Satellite />} />
        <Route path="landcover" element={<Landcover />} />
        <Route path="change" element={<ChangeDetection />} />
        <Route path="parcels" element={<Parcels />} />
        <Route path="encroachment" element={<Encroachment />} />
        <Route path="review" element={<Review />} />
        <Route path="reports" element={<Reports />} />
        <Route path="model" element={<ModelPerformance />} />
        <Route path="sources" element={<DataSources />} />
        <Route path="settings" element={<Settings />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  )
}
