import service from './index'

// Reports of the earlier feed simulations, read-only (meeting reports: api/meeting.js)
export const getReport = (reportId) => service.get(`/api/report/${reportId}`)
