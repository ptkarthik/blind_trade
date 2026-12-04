import axios from 'axios';
import axiosRetry from 'axios-retry';

const api = axios.create({
    baseURL: '/api/v1',
    timeout: 120000,
    headers: {
        'Content-Type': 'application/json',
    },
});

// Retry failing requests 3 times with exponential backoff
axiosRetry(api, {
    retries: 3,
    retryDelay: axiosRetry.exponentialDelay,
    retryCondition: (error) => {
        return axiosRetry.isNetworkOrIdempotentRequestError(error) || error.code === 'ECONNABORTED';
    }
});

// Attach token to every request
api.interceptors.request.use((config) => {
    const token = localStorage.getItem('blind_trade_token');
    if (token) {
        config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
});

// Handle 401 Unauthorized globally
api.interceptors.response.use(
    (response) => response,
    (error) => {
        // A failed login/register is also a 401: let the login form show the
        // error instead of reloading the page (which looked like "nothing happened").
        const url: string = error.config?.url || '';
        const isAuthCall = url.includes('/auth/login') || url.includes('/auth/register');
        if (error.response && error.response.status === 401 && !isAuthCall) {
            localStorage.removeItem('blind_trade_token');
            window.location.reload();
        }
        return Promise.reject(error);
    }
);

export const authApi = {
    login: (username: string, password: string) => {
        const formData = new FormData();
        formData.append('username', username);
        formData.append('password', password);
        return api.post('/auth/login', formData, {
            headers: { 'Content-Type': 'multipart/form-data' }
        });
    },
    register: (username: string, password: string) => {
        return api.post('/auth/register', { username, password });
    },
    getMe: () => api.get('/auth/me'),
    getUsers: () => api.get('/auth/users'),
    toggleAdmin: (userId: string) => api.post(`/auth/users/${userId}/toggle_admin`),
};

export const marketApi = {
    getStatus: () => api.get('/market/status'),
    getLivePrice: (symbol: string) => api.get(`/market/live/${symbol}`),
    search: (query: string) => api.get(`/market/search?q=${query}`),
};

export const kiteApi = {
    getStatus: () => api.get('/market/kite/status'),
    login: () => api.post('/market/kite/login'),
};

export const signalApi = {
    getTodaySignals: (mode = 'swing', jobId?: string) => api.get(`/signals/today?mode=${mode}${jobId ? `&job_id=${jobId}` : ''}`),
    analyze: (symbol: string, mode = 'swing') => api.get(`/signals/${symbol}?mode=${mode}`),
    getSectorSignals: (mode = 'intraday', jobId?: string) => api.get(`/signals/sectors?mode=${mode}${jobId ? `&job_id=${jobId}` : ''}`),
    getPortfolioAnalysis: () => api.get('/signals/portfolio'),
};

export const jobsApi = {
    triggerScan: (type: string) => api.post('/jobs/scan', { type }),
    getStatus: (type?: string) => api.get(`/jobs/status${type ? `?job_type=${type}` : ''}`),
    stop: (type?: string) => api.post(`/jobs/stop${type ? `?job_type=${type}` : ''}`),
    pause: (type?: string) => api.post(`/jobs/pause${type ? `?job_type=${type}` : ''}`),
    resume: (type?: string) => api.post(`/jobs/resume${type ? `?job_type=${type}` : ''}`),
    getResults: (jobId: string) => api.get(`/jobs/${jobId}/results`),
};

export const papertradeApi = {
    getAccount: () => api.get('/papertrades/account'),
    placeOrder: (data: any) => api.post('/papertrades/buy', data),
    getTrades: () => api.get('/papertrades/trades'),
    getDailyHistory: () => api.get('/papertrades/history/daily'),
    closeTrade: (tradeId: string) => api.patch(`/papertrades/close/${tradeId}`),
    resetAccount: () => api.post('/papertrades/reset_account'),
};

export const settingsApi = {
    get: (key: string) => api.get(`/settings/${key}`),
    update: (key: string, value: string) => api.post('/settings', { key, value }),
};

export const systemApi = {
    getLogs: (service: string = 'worker') => api.get(`/system/logs?service=${service}&lines=100`),
};

export const auditApi = {
    getReport: (date?: string) => api.get(`/audit/report${date ? `?date=${date}` : ''}`),
    triggerEvaluation: (date?: string) => api.post(`/audit/evaluate${date ? `?date=${date}` : ''}`),
    getHistory: (days = 7) => api.get(`/audit/history?days=${days}`),
    getTraps: () => api.get('/audit/traps'),
};

export const liveApi = {
    getDashboard: (date?: string) => api.get(`/live${date ? `?date=${date}` : ''}`),
    triggerCheck: () => api.post('/live/run'),
};

export const positionsApi = {
    getPortfolio: () => api.get('/positions/portfolio'),
    triggerEvaluation: () => api.post('/positions/evaluate_now'),
    addTrade: (data: any) => api.post('/positions/add_trade', data),
    closeTrade: (id: string) => api.patch(`/positions/close/${id}`),
};

export const brokerApi = {
    getMargins: () => api.get('/broker/margins'),
    placeOrder: (data: { symbol: string, quantity: number, transaction_type: string, order_type?: string, price?: number }) => api.post('/broker/order', data),
};

export default api;

export const forwardTestApi = {
    getScorecard: () => api.get('/forward-test/'),
    update: () => api.post('/forward-test/update'),
};

export const intradayChecklistApi = {
    getScorecard: () => api.get('/intraday-checklist/'),
    scan: () => api.post('/intraday-checklist/scan'),
    update: () => api.post('/intraday-checklist/update'),
};

export const longtermChecklistApi = {
    getScorecard: () => api.get('/longterm-checklist/'),
    run: () => api.post('/longterm-checklist/run'),
};
