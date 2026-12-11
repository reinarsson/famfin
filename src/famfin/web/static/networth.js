(function () {
  "use strict";

  var COLOR = "#1f5fbf";
  var HOLLOW_FILL = "#ffffff";
  var canvas = document.getElementById("networth-chart");
  var changeLine = document.getElementById("change");
  var buttons = document.querySelectorAll(".ranges button");
  var chart = null;

  // Axis labels only: ticks are positions on a scale, not data. Every figure shown as a
  // value (tooltips, change line) is a string formatted by the server.
  var axisNumbers = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
  var latestRequest = 0;

  function formatDate(milliseconds) {
    return new Date(milliseconds).toISOString().slice(0, 10);
  }

  function showChange(change, currency) {
    changeLine.className = "change";
    if (!change) {
      changeLine.textContent = "Change: not enough data in this range";
      return;
    }
    var text = "Change over range: " + change.amount_display + " " + currency;
    if (change.percent_display !== null) {
      text += " (" + change.percent_display + ")";
    }
    if (!change.complete) {
      text += " - incomplete: some amounts had no exchange rate";
    }
    changeLine.textContent = text;
    changeLine.classList.add(change.amount.charAt(0) === "-" ? "down" : "up");
  }

  function draw(series) {
    var points = series.points.map(function (point) {
      // Number() is for plotting position only.
      return {
        x: Date.parse(point.date + "T00:00:00Z"),
        y: Number(point.total),
        display: point.total_display,
        complete: point.complete,
        rangeStart: point.range_start
      };
    });
    var data = {
      datasets: [{
        label: "Net worth (" + series.currency + ")",
        data: points,
        borderColor: COLOR,
        backgroundColor: COLOR,
        tension: 0,
        pointRadius: 4,
        pointBackgroundColor: function (context) {
          var point = context.raw;
          return point && !point.complete ? HOLLOW_FILL : COLOR;
        },
        pointBorderColor: COLOR,
        pointBorderWidth: 2
      }]
    };
    if (chart) {
      chart.data = data;
      chart.update();
      return;
    }
    chart = new window.Chart(canvas, {
      type: "line",
      data: data,
      options: {
        responsive: true,
        maintainAspectRatio: false,
        parsing: false,
        scales: {
          x: {
            type: "linear",
            ticks: { callback: function (value) { return formatDate(value); }, maxTicksLimit: 8 }
          },
          y: { ticks: { callback: function (value) { return axisNumbers.format(value); } } }
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              title: function (items) { return formatDate(items[0].parsed.x); },
              label: function (item) {
                var text = item.raw.display + " " + series.currency;
                if (item.raw.rangeStart) { text += " (range start)"; }
                return item.raw.complete ? text : text + " (incomplete: a rate is missing)";
              }
            }
          }
        }
      }
    });
  }

  function load(range) {
    latestRequest += 1;
    var ticket = latestRequest;
    buttons.forEach(function (button) {
      button.classList.toggle("active", button.dataset.range === range);
    });
    var url = canvas.dataset.seriesUrl + "?range=" + encodeURIComponent(range);
    if (canvas.dataset.member) { url += "&member=" + encodeURIComponent(canvas.dataset.member); }
    fetch(url)
      .then(function (response) {
        if (!response.ok) { throw new Error("HTTP " + response.status); }
        return response.json();
      })
      .then(function (series) {
        // A slower reply for an earlier range must not overwrite the newest selection.
        if (ticket !== latestRequest) { return; }
        showChange(series.change, series.currency);
        draw(series);
      })
      .catch(function (error) {
        if (ticket !== latestRequest) { return; }
        changeLine.className = "change down";
        changeLine.textContent = "Could not load the chart (" + error.message + ")";
      });
  }

  buttons.forEach(function (button) {
    button.addEventListener("click", function () { load(button.dataset.range); });
  });
  load(canvas.dataset.range);
})();
