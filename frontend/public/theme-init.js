// Runs before first paint so the saved theme does not flash; external so the CSP needs no inline script.
(function(){try{var t=localStorage.getItem('capex-theme');if(t==='light'){document.documentElement.classList.remove('dark')}else{document.documentElement.classList.add('dark')}}catch(e){}})();
